#!/usr/bin/python3
"""Personal lint library: approval flow, both layers in order on touched files, and the guard that keeps
personal lint files out of every commit and push of a work repository."""
import json
import os
import re
import shutil
import sys
from pathlib import Path

from harness import Sandbox

sb = Sandbox("lint")
check = sb.check
order_log = sb.root / "order.log"
sb.env["ORDER_LOG"] = str(order_log)
real_sg = shutil.which("ast-grep", path=os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin")
bin_dir = sb.root / "bin"
# the repository's own linter: a stand-in for ruff that flags star imports and logs when it ran
(bin_dir / "ruff").write_text('#!/bin/sh\necho "ruff $*" >> "$ORDER_LOG"\nbad=0\nfor f in "$@"; do case "$f" in -*|check) ;; '
                              '*) if grep -n "import \\*" "$f"; then bad=1; fi;; esac; done\nexit $bad\n')
(bin_dir / "ruff").chmod(0o755)
if real_sg:
    (bin_dir / "sg-logged").write_text('#!/bin/sh\necho "ast-grep $1" >> "$ORDER_LOG"\nexec %s "$@"\n' % real_sg)
    (bin_dir / "sg-logged").chmod(0o755)
out = sb.install()
sb.config(ast_grep_bin=str(bin_dir / "sg-logged") if real_sg else "ast-grep-missing")
gitconfig = (sb.root / ".gitconfig").read_text()
check('[hook "personal-brain-guard-commit"]' in gitconfig and "event = pre-commit" in gitconfig
      and "event = pre-push" in gitconfig and "git-guard pre-push" in gitconfig,
      "install adds config-based pre-commit and pre-push hooks to the global Git config")
check("Git guard set in your global Git config and verified" in out.stdout, "install proves the guard blocks a commit")
claude = json.loads((sb.root / "claude.json").read_text())["hooks"]
check(any(g.get("matcher") == "Edit|Write|MultiEdit|NotebookEdit" and g["hooks"][0]["command"].endswith("hook tool")
          for g in claude["PostToolUse"]), "Claude runs the lint hook after edits")
lint_dir = sb.home / "lint"
check((lint_dir / "sgconfig.yml").is_file() and (lint_dir / "rules").is_dir(), "the library lives in the brain home")

repo = sb.repo("app")
(repo / "ruff.toml").write_text("line-length = 100\n")
(repo / "src").mkdir()
(repo / "src" / "old.py").write_text('print("a")\nprint("b")\n')
sb.git(repo, "add", "-A")
sb.git(repo, "commit", "-qm", "app with its own linter")
exclude_before = (repo / ".git" / "info" / "exclude").read_text()


def propose(data, **extra):
    path = sb.root / ("proposal-%s.json" % data.get("id", "x"))
    path.write_text(json.dumps(data))
    return sb.mind("lint", "propose", path, "--in", repo, **extra)


def edit_hook(path, provider=None, tool="Edit"):
    payload = {"session_id": "e1", "cwd": str(repo), "hook_event_name": "PostToolUse", "tool_name": tool,
               "tool_input": {"file_path": str(path)} if tool != "apply_patch"
               else {"command": "*** Begin Patch\n*** Update File: %s\n*** End Patch\n" % path.relative_to(repo)}}
    return sb.hook("tool", payload, provider)[0]


NO_PRINT = {"id": "no-print", "language": "python", "rule": {"pattern": "print($$$ARGS)"},
            "message": "Use the logger instead of print", "catches": "print() calls",
            "why": "prints leak into production logs", "bad": 'print("hi")\n', "good": 'log.info("hi")\n',
            "seen": ["app/src/a.py, chat 1", "app/src/b.py, chat 2"]}

if not real_sg:
    sb.skip("ast-grep is not installed (brew install ast-grep): approval flow and lint layers not exercised")
else:
    (repo / "src" / "new.py").write_text('from os import *\nprint("debug")\n')
    check(edit_hook(repo / "src" / "new.py") is None and not order_log.exists(),
          "with no approved rule the edit hook stays silent and runs nothing")
    # proposals that must be refused
    r = propose(dict(NO_PRINT, seen=["once"]))
    check(r.returncode != 0 and "at least twice" in r.stderr, "a mistake seen once cannot become a rule")
    r = propose(dict(NO_PRINT, id="wrong-example", rule={"pattern": "logger.debug($$$)"}))
    check(r.returncode != 0 and "bad example is not flagged" in r.stderr, "a rule that misses its own bad example is refused")
    r = propose(dict(NO_PRINT, id="relax", severity="off"))
    check(r.returncode != 0 and "only add checks" in r.stderr, "a rule cannot switch checks off")
    # a valid proposal waits for the user
    r = propose(NO_PRINT)
    # old.py has two prints and the seeded new.py one
    check(r.returncode == 0 and "Existing code it would flag: 3 in" in r.stdout and "Why: prints leak" in r.stdout
          and 'print("hi")' in r.stdout and "lint approve no-print" in r.stdout,
          "a proposal shows what it catches, why, examples and how many existing lines it flags")
    check((lint_dir / "proposals" / "no-print.yml").exists() and not (lint_dir / "rules" / "no-print.yml").exists(),
          "nothing is added automatically: the proposal waits")
    check("wait for the user's decision: no-print" in (sb.home / "state" / "context.md").read_text(),
          "chats are told a proposal waits for the user")
    check(sb.mind("lint", "check", repo / "src" / "new.py").stdout.startswith("No approved personal rules"),
          "a waiting proposal does not run")
    r = sb.mind("lint", "approve", "no-print", MIND_LEARNER="1")
    check(r.returncode != 0 and (lint_dir / "proposals" / "no-print.yml").exists(), "the learner cannot approve a rule")
    r = sb.mind("lint", "approve", "no-print")
    rule_text = (lint_dir / "rules" / "no-print.yml").read_text()
    check(r.returncode == 0 and "approved: " in rule_text and "why: \"prints leak" in rule_text
          and "wait for the user's decision" not in (sb.home / "state" / "context.md").read_text(),
          "approval moves the rule into the library with the approval date")

    # both layers, in order, on the touched file only
    order_log.unlink(missing_ok=True)
    out = edit_hook(repo / "src" / "new.py")
    reason = (out or {}).get("reason", "")
    check(out and out.get("decision") == "block", "a seeded violation of a personal rule is caught after the edit")
    check(reason.index("1. repository linter (ruff): FAILED") < reason.index("2. personal rules: FAILED")
          and "new.py:2 [no-print]" in reason and "old.py" not in reason,
          "the report puts the repository's linter first and covers only the touched file")
    runs = order_log.read_text().splitlines()
    check(len(runs) == 2 and runs[0].startswith("ruff check") and "src/new.py" in runs[0] and runs[1] == "ast-grep scan",
          "the repository's linter ran before the personal rules: %s" % runs)
    out = edit_hook(repo / "src" / "new.py", "codex", tool="apply_patch")
    check(out and out.get("decision") == "block" and "no-print" in out["reason"], "Codex: a patched file is linted too")
    (repo / "src" / "clean.py").write_text("log.info('ok')\n")
    check(edit_hook(repo / "src" / "clean.py") is None, "a clean edit is silent")
    status = sb.git(repo, "status", "--porcelain", "-uall").stdout.split("\n")
    check(sorted(l for l in status if l) == ["?? src/clean.py", "?? src/new.py"]
          and (repo / ".git" / "info" / "exclude").read_text() == exclude_before,
          "linting writes nothing into the repository, not even .git/info/exclude")
    os.unlink(repo / "src" / "new.py")
    os.unlink(repo / "src" / "clean.py")

    # rejected proposals are never proposed again
    no_eval = dict(NO_PRINT, id="no-eval", rule={"pattern": "eval($$$)"}, message="No eval", bad="eval(x)\n", good="int(x)\n")
    check(propose(no_eval).returncode == 0, "a second proposal is saved")
    r = sb.mind("lint", "reject", "no-eval", "--reason", "too strict for scripts")
    rejected = [json.loads(l) for l in (lint_dir / "rejected.jsonl").read_text().splitlines()]
    check(r.returncode == 0 and rejected[-1]["id"] == "no-eval" and rejected[-1]["reason"] == "too strict for scripts"
          and not (lint_dir / "proposals" / "no-eval.yml").exists(), "a rejection is logged with its reason")
    r1, r2 = propose(no_eval), propose(dict(no_eval, id="no-eval-again"))
    check(r1.returncode != 0 and r2.returncode != 0 and "rejected this rule" in r2.stderr,
          "the same rule is refused again, even under a new id")

    # periodic review: rules that never fire are listed until the user reviews them
    no_exec = dict(NO_PRINT, id="no-exec", rule={"pattern": "exec($$$)"}, message="No exec", bad="exec(x)\n", good="run(x)\n")
    propose(no_exec)
    sb.mind("lint", "approve", "no-exec")
    path = lint_dir / "rules" / "no-exec.yml"
    path.write_text(re.sub(r'approved: "[0-9-]+"', 'approved: "2026-01-01"', path.read_text()))
    sb.run(sys.executable, "-c", "import sys; sys.path.insert(0, %r); import lint; lint.weekly_review()" % str(sb.home / "engine"))
    sb.mind("render")
    context = (sb.home / "state" / "context.md").read_text()
    check("never fired in 30 days: no-exec" in context and "no-print" not in context.split("never fired")[1],
          "the weekly review lists only the rule that never fires")
    out = sb.mind("lint", "review").stdout
    check("no-print: fired 2 time(s)" in out and "no-exec: fired 0 time(s)" in out and "NEVER FIRES" in out
          and "Rejected earlier: 1" in out, "review shows how often each rule fired: %s" % out)
    check("never fired" not in (sb.home / "state" / "context.md").read_text(), "reviewing clears the notice")
    check("2 approved, 0 waiting" in sb.mind("status").stdout, "status counts the rules")
    check(sb.mind("lint", "test").returncode == 0, "every rule still flags its bad example and passes its good one")
    r = sb.mind("lint", "remove", "no-exec")
    check(r.returncode == 0 and not path.exists() and "no-exec" in (lint_dir / "removed.jsonl").read_text(),
          "a rule can be removed, and its text is kept locally")

# ---- the guard: personal lint files never reach a commit or push of a work repository ----
rule_file = lint_dir / "rules" / "no-print.yml"
if not rule_file.exists():  # without ast-grep, write an approved rule directly
    sys.path.insert(0, str(sb.home / "engine"))
    os.environ.update(sb.env)
    import lint
    rule_file.write_text(lint.dump_rule({"id": "no-print", "language": "python", "rule": {"pattern": "print($$$)"},
                                         "message": "m", "metadata": {"why": "w", "approved": "2026-12-04"}}))
head = lambda: sb.git(repo, "rev-parse", "HEAD").stdout


def try_commit(name, text, git="git"):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    before = head()
    sb.run(git, "-C", repo, "add", "--", name)
    r = sb.run(git, "-C", repo, "commit", "-qm", "add " + name)
    blocked = r.returncode != 0 and head() == before
    sb.run(git, "-C", repo, "reset", "-q", "--", name)
    path.unlink()
    return blocked, r.stderr


blocked, err = try_commit("lint/no-print.yml", rule_file.read_text())
check(blocked and "blocked this commit" in err and "personal lint marker" in err, "committing a personal rule file is blocked")
stripped = "".join(l for l in rule_file.read_text().splitlines(True) if not l.startswith("#"))
blocked, err = try_commit("config/rules.yaml", stripped)
check(blocked and "a copy of a personal lint rule" in err, "a copy with the marker stripped is still blocked")
blocked, _ = try_commit("tools/.personal-brain/notes.md", "# notes\n")
check(blocked, "anything under a .personal-brain folder is blocked")
blocked, _ = try_commit("lint/sgconfig.yml", (lint_dir / "sgconfig.yml").read_text())
check(blocked, "the library's ast-grep config is blocked too")
if Path("/usr/bin/git").exists():
    blocked, _ = try_commit("lint/no-print.yml", rule_file.read_text(), git="/usr/bin/git")
    check(blocked, "the guard also runs with Apple's /usr/bin/git")
blocked, err = try_commit("src/ok.py", "x = 1\n")
check(not blocked, "an ordinary commit goes through: %s" % err)
sb.git(repo, "reset", "-q", "--hard", "HEAD~1")

# --no-verify skips pre-commit, so the push is checked too: a PR can only come from a pushed branch
remote = sb.root / "remote.git"
sb.run("git", "init", "-q", "--bare", remote)
sb.git(repo, "remote", "add", "origin", str(remote))
check(sb.git(repo, "push", "-q", "origin", "main").returncode == 0, "a clean push goes through")
(repo / "ci").mkdir()
(repo / "ci" / "lint.yml").write_text(rule_file.read_text())
sb.git(repo, "add", "-A")
check(sb.git(repo, "commit", "-qm", "sneak", "--no-verify").returncode == 0, "(setup) --no-verify skips the commit check")
sb.git(repo, "checkout", "-qb", "feature")
(repo / "README.md").write_text("later commit\n")
sb.git(repo, "commit", "-qam", "later")
for branch in ("main", "feature"):
    r = sb.git(repo, "push", "-q", "origin", branch)
    check(r.returncode != 0 and "blocked this push" in r.stderr and "ci/lint.yml" in r.stderr,
          "pushing %s, which carries the rule in its history, is blocked" % branch)
check(sb.run("git", "--git-dir", remote, "log", "--format=%s", "main").stdout.splitlines() == ["app with its own linter", "start"]
      and sb.run("git", "--git-dir", remote, "rev-parse", "--verify", "-q", "feature").returncode != 0,
      "the remote never received the rule, so no PR can contain it")
sb.git(repo, "checkout", "-q", "main")
sb.git(repo, "reset", "-q", "--hard", "HEAD~1")
sb.git(repo, "branch", "-qD", "feature")
check(sb.git(repo, "push", "-q", "origin", "main").returncode == 0, "once the file is gone the push goes through")
sb.write_note("projects/x.md", "# X\n")
check(sb.git(sb.brain, "log", "-1", "--format=%s").stdout.strip() == "test: projects/x.md",
      "commits in the brain's own repository are not blocked")

# optional: personal lint on staged files at commit time (off by default)
if real_sg:
    sb.config(lint_on_commit=True)
    blocked, err = try_commit("src/debug.py", 'print("x")\n')
    check(blocked and "no-print" in err, "with lint_on_commit, a staged violation is blocked at commit")
    sb.config(lint_on_commit=False)
    blocked, _ = try_commit("src/debug.py", 'print("x")\n')
    check(not blocked, "lint_on_commit is off by default")
    sb.git(repo, "reset", "-q", "--hard", "HEAD~1")

r = sb.mind("uninstall")
check("personal-brain-guard" not in (sb.root / ".gitconfig").read_text(), "uninstall removes the Git guard")
sys.exit(sb.done())
