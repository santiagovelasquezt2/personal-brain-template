"""Personal lint rules: a private ast-grep library that runs after the repository's own linter.

Rules live only in <brain home>/lint, never in a work repository. An agent proposes a rule (lint/proposals/), the
person approves or rejects it, and only approved rules (lint/rules/) run. A hook in the global Git config blocks any
commit or push that would carry a personal rule into a repository.

    mind.py lint propose FILE.json | -     check a proposal and save it for the person to decide
    mind.py lint approve ID                the person said yes: the rule starts running
    mind.py lint reject ID --reason TEXT   the person said no: never proposed again
    mind.py lint review                    rules, how often each fired, rules that never fire, waiting proposals
    mind.py lint remove ID                 stop running a rule
    mind.py lint check FILE...             run both layers on files (what the edit hook does)
    mind.py lint test                      re-check every rule against its own examples

A proposal is JSON: {"id": "no-print", "language": "python", "rule": {"pattern": "print($$$)"},
"message": "Use the logger", "catches": "...", "why": "...", "bad": "print(x)", "good": "log.info(x)",
"seen": ["where the mistake happened", "the second time"]}. `severity` (warning or error) is optional.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import mind

LINT = mind.LINT
RULES = LINT / "rules"
PROPOSALS = LINT / "proposals"
REJECTED = LINT / "rejected.jsonl"
REMOVED = LINT / "removed.jsonl"
FIRES = LINT / "fires.jsonl"
REVIEW = LINT / "review.json"
SGCONFIG = LINT / "sgconfig.yml"
# Written into every file in the lint folder. Built from two halves so engine files never contain it.
MARKER = "personal-brain" + ":private-lint"
HEAD = "# %s: personal lint file. It lives only in the brain; never copy it into a repository.\n" % MARKER
GUARD_HOOKS = {"personal-brain-guard-commit": "pre-commit", "personal-brain-guard-push": "pre-push"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,60}$")
TOP = ("id", "language", "severity", "message", "note", "rule", "constraints", "utils", "files", "ignores")
META = ("catches", "why", "bad", "good", "seen", "existing", "proposed", "approved")
STALE_DAYS = 30


def say(msg):
    print(msg)


def today():
    return datetime.now().strftime("%Y-%m-%d")


# ---------- rule files: YAML that ast-grep reads and this module writes and reads back ----------

def _emit(key, value, pad):
    if (isinstance(value, str) and "\n" in value.strip("\n") and value[:1] not in " \t" and value.strip()
            and not value.endswith("\n\n")):  # a block reads like the code it holds
        body = "\n".join((pad + "  " + l) if l.strip() else "" for l in value.rstrip("\n").split("\n"))
        return "%s%s: %s\n%s" % (pad, key, "|" if value.endswith("\n") else "|-", body)
    text = json.dumps(value, indent=2 if isinstance(value, (dict, list)) and value else None, ensure_ascii=False)
    return "%s%s: %s" % (pad, key, text.replace("\n", "\n" + pad + "  "))


def dump_rule(rule):
    lines = [HEAD.rstrip("\n")]
    lines += [_emit(k, rule[k], "") for k in TOP if k in rule]
    meta = rule.get("metadata") or {}
    if meta:
        lines.append("metadata:")
        lines += [_emit(k, meta[k], "  ") for k in list(META) + sorted(set(meta) - set(META)) if k in meta]
    return "\n".join(lines) + "\n"


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _value(lines, i, indent, raw):
    """(value, next line) for the scalar, block or JSON that starts at lines[i]."""
    if raw in ("|", "|-", "|+"):
        block, j = [], i + 1
        while j < len(lines) and (not lines[j].strip() or _indent(lines[j]) > indent):
            block.append(lines[j])
            j += 1
        while block and not block[-1].strip():
            block.pop()
        cut = min([_indent(l) for l in block if l.strip()] or [0])
        return "\n".join(l[cut:] for l in block) + ("" if raw == "|-" else "\n"), j
    if raw[:1] in "{[\"" or raw in ("true", "false", "null") or re.match(r"^-?\d+(\.\d+)?$", raw):
        chunk, j = raw, i + 1
        while True:
            try:
                return json.loads(chunk), j
            except ValueError:
                if j >= len(lines) or (lines[j].strip() and _indent(lines[j]) <= indent):
                    break
                chunk += "\n" + lines[j]
                j += 1
    if raw.startswith("'") and raw.endswith("'") and len(raw) > 1:
        return raw[1:-1].replace("''", "'"), i + 1
    return raw.strip(), i + 1


def parse_rule(text):
    """Read a rule file this module wrote (or one edited in the same style)."""
    lines, out, nested, i = text.splitlines(), {}, None, 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        m = re.match(r"^( *)([\w-]+):[ \t]*(.*)$", line)
        if not m:
            raise ValueError("line %d is not `key: value`" % (i + 1))
        indent, key, raw = len(m.group(1)), m.group(2), m.group(3).strip()
        if indent == 0 and raw == "":
            nested = out.setdefault(key, {})
            i += 1
            continue
        target = out if indent == 0 else nested
        if target is None:
            raise ValueError("line %d is indented without a parent" % (i + 1))
        target[key], i = _value(lines, i, indent, raw)
    return out


def read_rule(path):
    try:
        return parse_rule(Path(path).read_text())
    except (OSError, ValueError):
        return None


def signature(text):
    """Same rule, even with comments, the marker or spacing removed."""
    rows = [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]
    return mind.sha("\n".join(rows))


def rule_files():
    return sorted(RULES.glob("*.yml")) if RULES.is_dir() else []


def proposal_files():
    return sorted(PROPOSALS.glob("*.yml")) if PROPOSALS.is_dir() else []


def setup_dirs():
    for d in (RULES, PROPOSALS):
        d.mkdir(parents=True, exist_ok=True)
    if not SGCONFIG.exists():
        SGCONFIG.write_text(HEAD + "ruleDirs:\n  - rules\n")


# ---------- running: the repository's linter first, then the personal rules ----------

def ast_grep():
    cfg = mind.load_config()
    return shutil.which(cfg.get("ast_grep_bin") or "ast-grep", path=mind.child_env(cfg)["PATH"])


def scan(rule_or_config, targets, cwd=None, stdin=None):
    """ast-grep matches as dicts. `rule_or_config` is a rule file (-r) or the library config (-c)."""
    exe = ast_grep()
    if not exe:
        raise RuntimeError("ast-grep is not installed (brew install ast-grep)")
    flag = "-c" if Path(rule_or_config).name == "sgconfig.yml" else "-r"
    args = [exe, "scan", flag, str(rule_or_config), "--json=stream"] + (["--stdin"] if stdin is not None else list(targets))
    r = subprocess.run(args, input=stdin, capture_output=True, text=True, cwd=cwd, timeout=60,
                       env=mind.child_env(mind.load_config()))
    if r.returncode not in (0, 1):
        raise RuntimeError("ast-grep failed: %s" % (r.stderr.strip() or r.stdout.strip())[:300])
    out = []
    for line in r.stdout.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


# (name, config files that mark the repo as using it, file extensions, command)
REPO_LINTERS = [
    ("ruff", ("ruff.toml", ".ruff.toml", "pyproject.toml:[tool.ruff"), (".py", ".pyi"), ["ruff", "check", "--quiet"]),
    ("eslint", ("eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts", ".eslintrc",
                ".eslintrc.js", ".eslintrc.cjs", ".eslintrc.json", ".eslintrc.yml", ".eslintrc.yaml"),
     (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"), ["eslint"]),
    ("biome", ("biome.json", "biome.jsonc"), (".js", ".jsx", ".ts", ".tsx", ".json", ".css"), ["biome", "lint"]),
    ("swiftlint", (".swiftlint.yml",), (".swift",), ["swiftlint", "lint", "--quiet"]),
    ("rubocop", (".rubocop.yml",), (".rb",), ["rubocop", "--format", "simple"]),
]


def _uses(root, marker):
    name, _, needle = marker.partition(":")
    p = root / name
    return p.is_file() and (not needle or needle in mind.read_text(p))


def repo_linter(root, files):
    """(name, argv) for the repository's own linter on these files, or (name, None) when it isn't installed.
    `repo_linters` in config.json overrides detection for a folder: {"folder": ..., "command": [...], "extensions": [...]}."""
    cfg = mind.load_config()
    for entry in cfg.get("repo_linters") or []:
        folder = os.path.realpath(os.path.expanduser(str(entry.get("folder", ""))))
        if folder and (str(root) == folder or str(root).startswith(folder + "/")):
            exts = tuple(entry.get("extensions") or ())
            mine = [f for f in files if not exts or f.endswith(exts)]
            return (entry.get("name") or "configured linter", list(entry["command"]) + mine) if mine else None
    path = mind.child_env(cfg)["PATH"]
    for name, markers, exts, command in REPO_LINTERS:
        mine = [f for f in files if f.endswith(exts)]
        if not mine or not any(_uses(root, m) for m in markers):
            continue
        local = [root / "node_modules" / ".bin" / command[0], root / ".venv" / "bin" / command[0]]
        exe = next((str(p) for p in local if os.access(str(p), os.X_OK)), None) or shutil.which(command[0], path=path)
        return (name, [exe] + command[1:] + mine) if exe else (name, None)
    return None


def repo_root(path):
    r = subprocess.run(["git", "-C", str(Path(path).parent), "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True, timeout=10)
    return Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else Path(path).parent


def record_fires(findings, via):
    if findings:
        LINT.mkdir(parents=True, exist_ok=True)
        with open(FIRES, "a") as f:
            for x in findings:
                f.write(json.dumps({"at": mind.now_iso(), "rule": x["rule"], "file": mind.tilde(x["path"]), "via": via}) + "\n")


def lint_files(files, via="check"):
    """Both layers on the given files only, in order: each repository's linter, then the personal rules.
    Returns {"layers": [(title, ok, text)], "findings": [...], "failed": bool}. Nothing is written into the repository."""
    files = sorted({os.path.realpath(f) for f in files if os.path.isfile(f)})
    files = [f for f in files if not f.startswith(os.path.realpath(str(mind.ROOT)) + "/")]
    result = {"layers": [], "findings": [], "failed": False}
    if not files or not rule_files():
        return result  # no approved rule yet: the layered check is off
    by_root = {}
    for f in files:
        by_root.setdefault(repo_root(f), []).append(f)
    for root, mine in sorted(by_root.items()):
        rel = [os.path.relpath(f, str(root)) for f in mine]
        linter = repo_linter(root, rel)
        if linter and linter[1]:
            r = subprocess.run(linter[1], cwd=str(root), capture_output=True, text=True, timeout=90,
                               env=mind.child_env(mind.load_config()))
            ok = r.returncode == 0
            result["failed"] |= not ok
            result["layers"].append(("repository linter (%s)" % linter[0], ok, mind.clip((r.stdout + r.stderr).strip(), 1500)))
        elif linter:
            result["layers"].append(("repository linter (%s)" % linter[0], True, "configured, but %s is not installed; skipped" % linter[0]))
        else:
            result["layers"].append(("repository linter", True, "none found for these files"))
        found = [{"rule": m.get("ruleId", "?"), "path": str(root / m.get("file", "")), "line": m["range"]["start"]["line"] + 1,
                  "message": m.get("message", ""), "why": m.get("note") or ""}
                 for m in scan(SGCONFIG, rel, cwd=str(root))]
        result["findings"] += found
        text = "\n".join("- %s:%d [%s] %s%s" % (mind.tilde(x["path"]), x["line"], x["rule"], x["message"],
                                                 (" Why: " + x["why"]) if x["why"] else "") for x in found)
        result["layers"].append(("personal rules", not found, text or "no findings"))
    result["failed"] |= bool(result["findings"])
    record_fires(result["findings"], via)
    return result


def report(result):
    return "\n".join("%d. %s: %s%s" % (i + 1, title, "passed" if ok else "FAILED", ("\n" + text) if text else "")
                     for i, (title, ok, text) in enumerate(result["layers"]))


def post_edit(files):
    """The edit hook: a report the agent must act on, or "" when both layers pass."""
    result = lint_files(files, via="edit")
    if not result["failed"]:
        return ""
    return ("Lint after your edit (the repository's own linter first, then the user's personal rules). Fix what your "
            "edit introduced before you continue; leave older problems unless the user asks.\n" + report(result))


# ---------- the approval flow ----------

def _load_input(arg):
    raw = sys.stdin.read() if arg == "-" else Path(arg).read_text()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise SystemExit("A proposal is one JSON object.")
    return data


def rejected_rows():
    return mind.read_rows(REJECTED)


def check_examples(rule_path, language_rule):
    """The bad example must be flagged and the good one must not be."""
    meta = language_rule.get("metadata") or {}
    bad = scan(rule_path, [], stdin=meta.get("bad", ""))
    good = scan(rule_path, [], stdin=meta.get("good", ""))
    problems = []
    if not bad:
        problems.append("the bad example is not flagged")
    if good:
        problems.append("the good example is flagged too")
    return problems


def propose(arg, where):
    data = _load_input(arg)
    rid = str(data.get("id", ""))
    missing = [k for k in ("id", "language", "rule", "message", "why", "bad", "good", "seen") if not data.get(k)]
    if missing:
        raise SystemExit("Proposal refused: missing %s." % ", ".join(missing))
    if not ID_RE.match(rid):
        raise SystemExit("Proposal refused: the id must be lowercase words joined by dashes.")
    seen = data["seen"] if isinstance(data["seen"], list) else [data["seen"]]
    if len(seen) < 2:
        raise SystemExit("Proposal refused: a rule needs the same mistake seen at least twice (`seen` lists each time).")
    if (RULES / (rid + ".yml")).exists() or (PROPOSALS / (rid + ".yml")).exists():
        raise SystemExit("Proposal refused: %s already exists." % rid)
    severity = data.get("severity") or "warning"
    if severity not in ("warning", "error"):
        raise SystemExit("Proposal refused: severity must be warning or error; personal rules only add checks.")
    rule = {"id": rid, "language": data["language"], "severity": severity, "message": data["message"],
            "note": data["why"], "rule": data["rule"]}
    for k in ("constraints", "utils", "files", "ignores"):
        if data.get(k):
            rule[k] = data[k]
    rule["metadata"] = {"catches": data.get("catches") or data["message"], "why": data["why"],
                        "bad": data["bad"], "good": data["good"], "seen": seen, "proposed": today()}
    sig = signature(json.dumps(rule["rule"], sort_keys=True))
    for row in rejected_rows():
        if row.get("id") == rid or row.get("rule") == sig:
            raise SystemExit("Proposal refused: the user rejected this rule on %s (%s). Do not propose it again."
                             % (row.get("at", "?")[:10], row.get("reason") or "no reason given"))
    setup_dirs()
    with tempfile.TemporaryDirectory(prefix="personal-lint-") as tmp:  # outside every repository
        path = Path(tmp) / (rid + ".yml")
        path.write_text(dump_rule(rule))
        problems = check_examples(path, rule)
        if problems:
            raise SystemExit("Proposal refused: %s. Fix the rule or the examples." % "; ".join(problems))
        target = Path(where or os.getcwd())
        target = repo_root(target / "x") if target.is_dir() else target
        hits = scan(path, ["."], cwd=str(target))
        rule["metadata"]["existing"] = {"folder": mind.tilde(str(target)), "count": len(hits)}
        (PROPOSALS / (rid + ".yml")).write_text(dump_rule(rule))
    mind.render_context()
    say(summary(rule, waiting=True))
    say("\nShow this to the user. Approve only when they say yes: python3 %s lint approve %s" % (mind.ENGINE / "mind.py", rid))
    say("If they say no: python3 %s lint reject %s --reason \"their reason\"" % (mind.ENGINE / "mind.py", rid))


def summary(rule, waiting=False):
    meta = rule.get("metadata") or {}
    ex = meta.get("existing") or {}
    lines = ["%s rule `%s` (%s, %s)" % ("Proposed" if waiting else "Personal", rule.get("id"), rule.get("language"), rule.get("severity")),
             "Catches: %s" % meta.get("catches", rule.get("message")),
             "Why: %s" % meta.get("why", ""),
             "Bad:\n%s" % "\n".join("    " + l for l in str(meta.get("bad", "")).splitlines()),
             "Good:\n%s" % "\n".join("    " + l for l in str(meta.get("good", "")).splitlines()),
             "Seen: %s" % "; ".join(str(s) for s in meta.get("seen", []))]
    if ex:
        lines.append("Existing code it would flag: %s in %s" % (ex.get("count"), ex.get("folder")))
    if meta.get("approved"):
        lines.append("Approved: %s" % meta["approved"])
    return "\n".join(lines)


def approve(rid):
    if os.environ.get("MIND_LEARNER"):
        raise SystemExit("The learner cannot approve lint rules. Only the user can.")
    src = PROPOSALS / (rid + ".yml")
    rule = read_rule(src) if src.exists() else None
    if not rule:
        raise SystemExit("No proposal named %s. `lint review` lists them." % rid)
    rule.setdefault("metadata", {})["approved"] = today()
    problems = check_examples(src, rule)
    if problems:
        raise SystemExit("Not approved: %s." % "; ".join(problems))
    RULES.mkdir(parents=True, exist_ok=True)
    (RULES / (rid + ".yml")).write_text(dump_rule(rule))
    src.unlink()
    mind.render_context()
    say("Approved %s. It now runs after edits, on top of each repository's own linter." % rid)


def reject(rid, reason):
    src = PROPOSALS / (rid + ".yml")
    rule = read_rule(src) if src.exists() else None
    if not rule:
        raise SystemExit("No proposal named %s." % rid)
    with open(REJECTED, "a") as f:
        f.write(json.dumps({"at": mind.now_iso(), "id": rid, "rule": signature(json.dumps(rule.get("rule"), sort_keys=True)),
                            "catches": (rule.get("metadata") or {}).get("catches"), "reason": reason or ""}) + "\n")
    src.unlink()
    mind.render_context()
    say("Rejected %s. It will not be proposed again." % rid)


def remove(rid):
    src = RULES / (rid + ".yml")
    if not src.exists():
        raise SystemExit("No approved rule named %s." % rid)
    with open(REMOVED, "a") as f:
        f.write(json.dumps({"at": mind.now_iso(), "id": rid, "text": src.read_text()}) + "\n")
    src.unlink()
    mind.render_context()
    say("Removed %s (its text is kept in %s)." % (rid, REMOVED))


def stale_rules(days=STALE_DAYS):
    """Approved rules that have not fired in `days` days and are at least that old."""
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    fired = {r.get("rule") for r in mind.read_rows(FIRES, since)}
    out = []
    for p in rule_files():
        rule = read_rule(p) or {}
        approved = str((rule.get("metadata") or {}).get("approved") or "0000")
        if p.stem not in fired and approved <= since:
            out.append(p.stem)
    return out


def weekly_review():
    """Called by the weekly cleanup: rules that never fire are listed for the person until they review them."""
    stale = stale_rules()
    old = mind.read_json(REVIEW, {})
    mind.write_json_atomic(REVIEW, {"at": mind.now_iso(), "stale": stale, "reviewed": old.get("reviewed")})
    return stale


def notice():
    """One line for the chat context while the person has something to decide."""
    out = ""
    waiting = [p.stem for p in proposal_files()]
    if waiting:
        out += ("- Notice: personal lint rule proposal(s) wait for the user's decision: %s. Tell the user once, in one "
                "sentence, and offer `python3 %s lint review`.\n" % (", ".join(waiting), mind.ENGINE / "mind.py"))
    review = mind.read_json(REVIEW, {})
    stale = [s for s in review.get("stale") or [] if (RULES / (s + ".yml")).exists()]
    if stale and not review.get("reviewed"):
        out += ("- Notice: personal lint rule(s) never fired in %d days: %s. Tell the user once; they can keep them or "
                "run `python3 %s lint remove <id>`.\n" % (STALE_DAYS, ", ".join(stale), mind.ENGINE / "mind.py"))
    return out


def review():
    since = (datetime.now() - timedelta(days=STALE_DAYS)).strftime("%Y-%m-%d")
    fires = mind.read_rows(FIRES)
    stale = set(stale_rules())
    say("Approved personal rules (%s):" % RULES)
    for p in rule_files():
        rule = read_rule(p) or {"id": p.stem}
        mine = [r for r in fires if r.get("rule") == p.stem]
        recent = sum(r["at"][:10] >= since for r in mine)
        say("- %s: fired %d time(s), %d in the last %d days%s. %s" % (
            p.stem, len(mine), recent, STALE_DAYS, ", NEVER FIRES, consider removing it" if p.stem in stale else "",
            (rule.get("metadata") or {}).get("catches", "")))
    if not rule_files():
        say("  (none)")
    say("\nWaiting for your decision:")
    for p in proposal_files():
        say(summary(read_rule(p) or {"id": p.stem}, waiting=True) + "\n")
    if not proposal_files():
        say("  (none)")
    say("\nRejected earlier: %d" % len(rejected_rows()))
    state = mind.read_json(REVIEW, {})
    mind.write_json_atomic(REVIEW, dict(state, reviewed=mind.now_iso()))
    mind.render_context()


def status_line():
    rules, waiting = rule_files(), proposal_files()
    if not rules and not waiting:
        return "(no rules yet)"
    stale = stale_rules()
    return "%d approved, %d waiting for a decision%s" % (len(rules), len(waiting),
                                                       "; never fired in %d days: %s" % (STALE_DAYS, ", ".join(stale)) if stale else "")


def test_rules():
    bad = 0
    for p in rule_files() + proposal_files():
        rule = read_rule(p)
        problems = ["cannot read the file"] if not rule else check_examples(p, rule)
        say("%s %s%s" % ("ok  " if not problems else "FAIL", p.stem, (": " + "; ".join(problems)) if problems else ""))
        bad += bool(problems)
    return 1 if bad else 0


# ---------- the guard: personal lint files never reach a shared repository ----------

def _signatures():
    return {signature(p.read_text()) for p in rule_files() + proposal_files() + [SGCONFIG] if p.is_file()}


def is_personal(path, data, sigs):
    if ".personal-brain" in Path(path).parts:
        return "a path inside .personal-brain"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if MARKER in text:
        return "the personal lint marker"
    if signature(text) in sigs:
        return "a copy of a personal lint rule"
    return None


def _git(*args, input=None):
    return subprocess.run(["git"] + list(args), capture_output=True, input=input, timeout=60)


def _blobs(raw):
    """[(path, blob sha)] from `--raw -z --no-abbrev` output; commit ids from diff-tree --stdin are skipped."""
    parts, out, i = raw.split(b"\0"), [], 0
    while i < len(parts):
        if parts[i].startswith(b":"):
            meta = parts[i].split()
            if i + 1 < len(parts) and len(meta) >= 5 and not meta[3].strip(b"0") == b"":
                out.append((parts[i + 1].decode("utf-8", "replace"), meta[3].decode()))
            i += 2
        else:
            i += 1
    return out


def _contents(items):
    """Read small blobs in one batch; rule files are tiny, so big files are skipped."""
    shas = sorted({s for _, s in items})
    if not shas:
        return {}
    check = _git("cat-file", "--batch-check", input="\n".join(shas).encode() + b"\n").stdout.decode().splitlines()
    small = [line.split()[0] for line in check if len(line.split()) == 3 and int(line.split()[2]) <= 200_000]
    out, data = {}, _git("cat-file", "--batch", input="\n".join(small).encode() + b"\n").stdout
    pos = 0
    while pos < len(data):
        nl = data.index(b"\n", pos)
        head = data[pos:nl].split()
        size = int(head[2])
        out[head[0].decode()] = data[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
    return out


def _pushed_commits(remote, lines):
    commits = []
    for line in lines:
        fields = line.split()
        if len(fields) != 4 or not fields[1].strip("0"):
            continue  # a branch deletion pushes nothing
        local, remote_sha = fields[1], fields[3]
        if remote_sha.strip("0") and _git("cat-file", "-e", remote_sha + "^{commit}").returncode == 0:
            rng = ["%s..%s" % (remote_sha, local)]
        else:
            rng = [local, "--not", "--remotes"]
        commits += _git("rev-list", *rng).stdout.decode().split()
    return list(dict.fromkeys(commits))


def git_guard(event, args):
    """Run by Git for every repository (hook.<name> in the global config). Returns the hook's exit code."""
    try:
        top = _git("rev-parse", "--show-toplevel").stdout.decode().strip()
        if not top or (os.path.realpath(top) + "/").startswith(os.path.realpath(str(mind.ROOT)) + "/"):
            return 0  # the brain's own repositories
        sigs = _signatures()
        if event == "pre-commit":
            items = _blobs(_git("diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-renames", "--diff-filter=ACMR").stdout)
        elif event == "pre-push":
            commits = _pushed_commits(args[0] if args else "", sys.stdin.read().splitlines())
            raw = _git("diff-tree", "--stdin", "-r", "--root", "--raw", "-z", "--no-abbrev", "--no-renames",
                       "--diff-filter=ACMR", input="\n".join(commits).encode() + b"\n").stdout if commits else b""
            items = _blobs(raw)
        else:
            return 0
        blobs = _contents(items)
        hits = sorted({"%s (%s)" % (p, why) for p, s in items
                       for why in [is_personal(p, blobs.get(s, b""), sigs)] if why})
        if hits:
            sys.stderr.write("Personal Brain blocked this %s: it carries personal lint files, which must never reach a "
                             "shared repository or a pull request.\n%s\nRemove them (git rm --cached <file>) and keep "
                             "them in %s. A tool that needs a local file in this repo can list it in "
                             ".git/info/exclude.\n" % ("commit" if event == "pre-commit" else "push",
                                                       "\n".join("  " + h for h in hits), LINT))
            return 1
        if event == "pre-commit" and mind.load_config().get("lint_on_commit"):
            files = [os.path.join(top, p) for p, _ in items]
            result = lint_files(files, via="commit")
            if result["findings"]:
                sys.stderr.write("Personal Brain lint on the staged files:\n%s\n" % report(result))
                return 1
        return 0
    except Exception as e:  # a bug here must not stop every commit on the machine
        mind.log("git guard failed open: %r" % (e,))
        sys.stderr.write("Personal Brain guard could not check this %s (%s); it was allowed.\n" % (event, e))
        return 0


def guard_command(event):
    return shlex.join([str(Path(sys.executable).resolve()), str(mind.ENGINE / "mind.py"), "git-guard", event])


def install_guard():
    for name, event in GUARD_HOOKS.items():
        for args in (("hook.%s.command" % name, guard_command(event)), ("--replace-all", "hook.%s.event" % name, event)):
            r = subprocess.run(["git", "config", "--global"] + list(args), capture_output=True, text=True,
                               env=mind.child_env(mind.load_config()))
            if r.returncode != 0:
                raise RuntimeError("git config failed: %s" % r.stderr.strip())


def uninstall_guard():
    for name in GUARD_HOOKS:
        subprocess.run(["git", "config", "--global", "--remove-section", "hook.%s" % name], capture_output=True,
                       env=mind.child_env(mind.load_config()))


def guard_installed():
    r = subprocess.run(["git", "config", "--global", "--get", "hook.personal-brain-guard-commit.command"],
                       capture_output=True, text=True, env=mind.child_env(mind.load_config()))
    return r.returncode == 0 and str(mind.ENGINE / "mind.py") in r.stdout


def verify_guard():
    """Prove the guard works with this Git: a throwaway repository must refuse to commit a marked file."""
    env = dict(mind.child_env(mind.load_config()), GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    env.pop("MIND_LEARNER", None)
    with tempfile.TemporaryDirectory(prefix="personal-brain-guard-") as tmp:
        run = lambda *a: subprocess.run(["git", "-C", tmp] + list(a), capture_output=True, text=True, env=env)
        run("init", "-q")
        Path(tmp, "rule.yml").write_text(HEAD + "id: probe\n")
        run("add", "rule.yml")
        blocked = run("-c", "commit.gpgsign=false", "commit", "-qm", "probe").returncode != 0
        version = subprocess.run(["git", "--version"], capture_output=True, text=True, env=env).stdout.strip()
    return blocked, version


# ---------- command line ----------

def main(args):
    sub = args[0] if args else "help"
    rest = args[1:]
    if sub == "propose" and rest:
        where = rest[rest.index("--in") + 1] if "--in" in rest else None
        propose(rest[0], where)
    elif sub == "approve" and rest:
        approve(rest[0])
    elif sub == "reject" and rest:
        reject(rest[0], rest[rest.index("--reason") + 1] if "--reason" in rest else "")
    elif sub in ("review", "list"):
        review()
    elif sub == "remove" and rest:
        remove(rest[0])
    elif sub == "check":
        result = lint_files(rest, via="check")
        say(report(result) or "No approved personal rules yet; nothing to check.")
        return 1 if result["failed"] else 0
    elif sub == "test":
        return test_rules()
    else:
        say(__doc__)
        return 0 if sub == "help" else 2
    return 0
