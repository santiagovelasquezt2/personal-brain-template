"""Install or remove the Personal Brain hooks for Claude, Codex, Cursor, Grok and Antigravity. Safe to re-run."""
import json
import os
import queue
import shlex
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import mind
import lint

MARKER = str(mind.ENGINE / "mind.py")  # identifies our hook entries
PY = str(Path(sys.executable).resolve())
TUNE_SKILL = Path("skills/tune-brain")
ENGINE_FILES = ["mind.py", "installer.py", "lint.py", "replay.py", "replay_prompt.md", "replay_output.schema.json", "learner_prompt.md", "cleanup_prompt.md", "learner_output.schema.json", "README.md",
                TUNE_SKILL / "SKILL.md"]

SEED_INDEX = """# Personal Brain

## How I work

## Map
"""


def say(msg):
    print("Personal Brain: " + msg)


def stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def backup(path):
    if path.exists():
        d = mind.STATE / "backups"
        d.mkdir(parents=True, exist_ok=True)
        owner = path.parent.name.lstrip(".") or "root"  # Codex and Cursor both have a hooks.json
        dest = d / ("%s-%s.%s.bak" % (owner, path.name, stamp()))
        shutil.copy2(str(path), str(dest))
        return dest
    return None


def hook_cmd(event, provider=None):
    args = [PY, MARKER, "hook", event]
    if provider:
        args.extend(["--provider", provider])
    return shlex.join(args)


def is_ours(hook, sub=None):
    """One of our handlers; with `sub`, only the handler for that hook command (start, stop, load, ...)."""
    try:
        args = shlex.split(hook.get("command") or "")
    except ValueError:
        return False
    return len(args) >= 4 and args[1:3] == [MARKER, "hook"] and sub in (None, args[3])


def add_hook(hooks, event, command, timeout, matcher=None):
    """Add or refresh our handler only. Other handlers, even in the same group, are left alone,
    and an existing handler keeps its position (Codex trust keys include that index)."""
    entry = {"type": "command", "command": command, "timeout": timeout}
    sub = shlex.split(command)[3]
    groups = hooks.setdefault(event, [])
    for g in groups:
        for i, h in enumerate(g.get("hooks", [])):
            if is_ours(h, sub):
                g["hooks"][i] = entry
                if matcher and all(is_ours(x) for x in g["hooks"]):
                    g["matcher"] = matcher
                return
    groups.append(dict({"matcher": matcher} if matcher else {}, hooks=[entry]))


CLAUDE_TOOLS = "Read|Edit|Write|MultiEdit|NotebookEdit|Bash|Grep|Glob"  # calls that name the files or folders they touch
CLAUDE_EDITS = "Edit|Write|MultiEdit|NotebookEdit"  # personal lint runs after these


def claude_hooks():
    """(event, command, timeout, matcher) for Claude Code."""
    return [("SessionStart", hook_cmd("start"), 10, None), ("SessionStart", hook_cmd("load"), 10, None),
            ("Stop", hook_cmd("stop", "claude"), 10, None), ("UserPromptSubmit", hook_cmd("prompt"), 5, None),
            ("PreToolUse", hook_cmd("tool"), 10, CLAUDE_TOOLS), ("PostToolUse", hook_cmd("tool"), 120, CLAUDE_EDITS)]


def codex_hooks():
    """Codex reads hook context after a tool call, so notes load from PostToolUse there."""
    return [("SessionStart", hook_cmd("start"), 10, None), ("SessionStart", hook_cmd("load", "codex"), 10, None),
            ("Stop", hook_cmd("stop", "codex"), 10, None), ("PostToolUse", hook_cmd("tool", "codex"), 120, None)]


def remove_hooks(hooks):
    for event in list(hooks):
        kept = []
        for g in hooks[event]:
            g["hooks"] = [h for h in g.get("hooks", []) if not is_ours(h)]
            if g["hooks"]:
                kept.append(g)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]


# ---------- layout ----------

def install_files():
    for d in (mind.ROOT, mind.BRAIN, mind.ENGINE, mind.STATE, mind.QUEUE):
        d.mkdir(parents=True, exist_ok=True)
    os.chmod(str(mind.ROOT), 0o700)
    src = Path(__file__).resolve().parent
    if src != mind.ENGINE.resolve():
        for name in ENGINE_FILES:
            destination = mind.ENGINE / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / name, destination)
    cfg = mind.load_config()
    if not mind.CONFIG.exists() or not os.path.isabs(cfg["codex_bin"]) or not os.access(cfg["codex_bin"], os.X_OK):
        # first install, or codex moved: store absolute paths, since GUI apps start hooks with a bare PATH
        path = mind.child_env(cfg)["PATH"]
        codex, node = shutil.which("codex", path=path), shutil.which("node", path=path)
        if not codex:
            raise SystemExit("Personal Brain: can't find the codex CLI; install it, then re-run install")
        saved = mind.read_json(mind.CONFIG, {})
        saved["codex_bin"] = codex
        saved["extra_path"] = sorted(set(saved.get("extra_path", [])) | {str(Path(codex).parent)}
                                     | ({str(Path(node).parent)} if node else set()))
        mind.write_json_atomic(mind.CONFIG, saved)  # only overrides; other settings use the engine defaults
        say("learner: %s on %s" % (cfg.get("model") or "Codex default", codex))
    if not (mind.BRAIN / ".git").exists():
        subprocess.run(["git", "init", "-q", str(mind.BRAIN)], check=True)
        subprocess.run(["git", "-C", str(mind.BRAIN), "config", "user.name", "Personal Brain"], check=True)
        subprocess.run(["git", "-C", str(mind.BRAIN), "config", "user.email", "personal-brain@localhost"], check=True)
    if not (mind.BRAIN / "index.md").exists():
        (mind.BRAIN / "index.md").write_text(SEED_INDEX)
        mind.git("add", "--", "index.md", check=True)
        mind.git("-c", "commit.gpgsign=false", "commit", "-q", "-m",
                 "Set up blank brain" + mind.model_tag("none", "none"), "--", "index.md", check=True)
    lint.setup_dirs()
    mind.render_context(cfg)
    say("brain ready at %s" % mind.BRAIN)


# ---------- Claude (also covers Grok, which reads Claude's settings) ----------

def install_claude():
    path = mind.CLAUDE_SETTINGS
    data = mind.read_json(path, None) if path.exists() else {}
    if not isinstance(data, dict):
        raise SystemExit("Personal Brain: %s is not valid JSON, not touching it" % path)
    hooks = data.setdefault("hooks", {})
    for event, command, timeout, matcher in claude_hooks():
        add_hook(hooks, event, command, timeout, matcher)
    backup(path)
    mind.write_json_atomic(path, data)
    say("Claude hooks set in %s" % path)


def uninstall_claude():
    path = mind.CLAUDE_SETTINGS
    data = mind.read_json(path, None)
    if not data:
        return
    backup(path)
    remove_hooks(data.get("hooks", {}))
    mind.write_json_atomic(path, data)
    say("Claude hooks removed")


# ---------- Codex ----------

def install_codex(trust=True):
    path = mind.CODEX_HOME / "hooks.json"
    data = mind.read_json(path, None) if path.exists() else {}
    if not isinstance(data, dict):
        raise SystemExit("Personal Brain: %s is not valid JSON, not touching it" % path)
    hooks = data.setdefault("hooks", {})
    for event, command, timeout, matcher in codex_hooks():
        add_hook(hooks, event, command, timeout, matcher)
    backup(path)
    mind.write_json_atomic(path, data)
    say("Codex hooks set in %s" % path)
    if trust:
        trust_codex_hooks()


class AppServer:
    """Minimal JSON-RPC client for `codex app-server` (what Codex's own /hooks screen uses)."""

    def __init__(self, codex_bin, env):
        self.p = subprocess.Popen([codex_bin, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, env=env)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.n = 0
        self.call("initialize", {"clientInfo": {"name": "mind-installer", "title": "Personal Brain", "version": "1"}})
        self.notify("initialized", {})

    def _read(self):
        for line in self.p.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def notify(self, method, params):
        self.p.stdin.write(json.dumps({"method": method, "params": params}) + "\n")
        self.p.stdin.flush()

    def call(self, method, params, timeout=60):
        self.n += 1
        rid = self.n
        self.p.stdin.write(json.dumps({"id": rid, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        end = time.time() + timeout
        while time.time() < end:
            try:
                line = self.lines.get(timeout=max(0.1, end - time.time()))
            except queue.Empty:
                break
            if line is None:
                break
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("id") == rid:
                if "error" in o:
                    raise RuntimeError("%s: %s" % (method, o["error"]))
                return o.get("result")
        raise RuntimeError("%s: no response from codex app-server" % method)

    def close(self):
        try:
            self.p.terminate()
            self.p.wait(5)
        except Exception:
            self.p.kill()


def our_codex_hooks(srv):
    """Our Codex handlers, matched exactly, so a foreign hook that mentions our path is never trusted."""
    res = srv.call("hooks/list", {"cwds": [str(Path.home())]})
    hooks = (res.get("data") or [{}])[0].get("hooks", [])
    mine = {command for _, command, _, _ in codex_hooks()}
    return [h for h in hooks if h.get("command") in mine]


def trust_codex_hooks(strict=True):
    """Codex keys trust by the hook's position in hooks.json, so another tool reordering it untrusts ours.
    Returns True when something had to be trusted."""
    cfg = mind.load_config()
    env = mind.child_env(cfg)
    env.pop("MIND_LEARNER", None)
    env["CODEX_HOME"] = str(mind.CODEX_HOME)
    srv = AppServer(mind.codex_path(cfg), env)
    try:
        ours = our_codex_hooks(srv)
        pending = [h for h in ours if h.get("trustStatus") != "trusted"]
        if pending:
            backup(mind.CODEX_HOME / "config.toml")
            srv.call("config/batchWrite", {
                "edits": [{
                    "keyPath": "hooks.state",
                    "value": {h["key"]: {"trusted_hash": h["currentHash"]} for h in pending},
                    "mergeStrategy": "upsert",
                }],
                "filePath": None, "expectedVersion": None, "reloadUserConfig": True,
            })
        after = our_codex_hooks(srv)
    finally:
        srv.close()
    states = sorted("%s=%s" % (h["eventName"], h["trustStatus"]) for h in after)
    if len(after) < len(codex_hooks()) or any(h["trustStatus"] != "trusted" for h in after):
        if strict:
            raise SystemExit("Personal Brain: Codex hooks are not trusted; open Codex and approve them in /hooks")
        raise RuntimeError("Codex hooks not trusted: %s" % (", ".join(states) or "not found"))
    if strict:
        say("Codex hook trust: %s" % ", ".join(states))
    return bool(pending)


def uninstall_codex():
    path = mind.CODEX_HOME / "hooks.json"
    data = mind.read_json(path, None)
    if not data:
        return
    backup(path)
    remove_hooks(data.get("hooks", {}))
    mind.write_json_atomic(path, data)
    say("Codex hooks removed")


# ---------- Cursor (Grok and other models in Cursor, including T3's Cursor provider) ----------

def install_cursor():
    path = mind.CURSOR_PROJECTS.parent / "hooks.json"
    data = mind.read_json(path, None) if path.exists() else {"version": 1}
    if not isinstance(data, dict):
        raise SystemExit("Personal Brain: %s is not valid JSON, not touching it" % path)
    hooks = data.setdefault("hooks", {})
    # sessionStart serves the Cursor CLI, which skips local plugin rules; the app and T3 use the rule file
    for event, cmd in (("sessionStart", hook_cmd("start", "cursor")), ("stop", hook_cmd("stop", "cursor"))):
        entries = hooks.setdefault(event, [])  # Cursor uses flat lists, not Claude's matcher groups
        entry = {"command": cmd, "timeout": 10}
        mine = [i for i, h in enumerate(entries) if is_ours(h)]
        if mine:
            entries[mine[0]] = entry
        else:
            entries.append(entry)
    data.setdefault("version", 1)
    backup(path)
    mind.write_json_atomic(path, data)
    say("Cursor hook set in %s" % path)
    # Cursor (and T3's Cursor provider) loads always-apply rules from plugins, so the brain ships as one.
    rule, manifest = mind.CURSOR_RULE, mind.CURSOR_PLUGIN / ".cursor-plugin" / "plugin.json"
    if rule.exists() and not rule.read_text().startswith(mind.CURSOR_RULE_HEAD):
        raise SystemExit("Personal Brain: %s exists and isn't ours, not touching it" % rule)
    rule.parent.mkdir(parents=True, exist_ok=True)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    mind.write_json_atomic(manifest, {
        "name": "personal-brain", "displayName": "Personal Brain", "version": "1.0.0",
        "description": "Supplies personal preferences and a map of sources to consult when relevant.",
        "rules": "./rules/"})
    rule.write_text(mind.CURSOR_RULE_HEAD)
    mind.render_context()
    say("Cursor plugin written: %s" % mind.CURSOR_PLUGIN)


def uninstall_cursor():
    path = mind.CURSOR_PROJECTS.parent / "hooks.json"
    data = mind.read_json(path, None)
    if not isinstance(data, dict):
        return
    backup(path)
    hooks = data.get("hooks", {})
    for event in list(hooks):
        hooks[event] = [h for h in hooks[event] if not is_ours(h)]
        if not hooks[event]:
            del hooks[event]
    mind.write_json_atomic(path, data)
    say("Cursor hooks removed")
    rule, manifest = mind.CURSOR_RULE, mind.CURSOR_PLUGIN / ".cursor-plugin" / "plugin.json"
    if rule.exists() and rule.read_text().startswith(mind.CURSOR_RULE_HEAD):
        rule.unlink()
        if manifest.exists():
            manifest.unlink()
        for d in (rule.parent, manifest.parent, mind.CURSOR_PLUGIN):
            try:
                d.rmdir()  # only if empty
            except OSError:
                pass
        say("Cursor plugin removed")


# ---------- Grok ----------

def install_grok():
    rules = mind.GROK_HOME / "rules"
    rules.mkdir(parents=True, exist_ok=True)
    link = rules / "personal-brain.md"
    if link.is_symlink() and Path(os.readlink(str(link))) == mind.CONTEXT:
        say("Grok rule already linked")
        return
    if link.exists() or link.is_symlink():
        raise SystemExit("Personal Brain: %s exists and isn't ours, not touching it" % link)
    link.symlink_to(mind.CONTEXT)
    say("Grok rule linked: %s -> %s" % (link, mind.CONTEXT))


def uninstall_grok():
    link = mind.GROK_HOME / "rules" / "personal-brain.md"
    if link.is_symlink() and Path(os.readlink(str(link))) == mind.CONTEXT:
        link.unlink()
        say("Grok rule removed")


# ---------- Antigravity (desktop app, IDE and agy CLI share ~/.gemini/config) ----------

def antigravity_hook_present():
    data = mind.read_json(mind.ANTIGRAVITY_HOME / "hooks.json", {}) or {}
    spec = data.get(mind.ANTIGRAVITY_HOOK) if isinstance(data, dict) else None
    return isinstance(spec, dict) and any(is_ours(h) for h in spec.get("Stop") or [] if isinstance(h, dict))


def install_antigravity():
    path = mind.ANTIGRAVITY_HOME / "hooks.json"
    data = mind.read_json(path, None) if path.exists() else {}
    if not isinstance(data, dict):
        raise SystemExit("Personal Brain: %s is not valid JSON, not touching it" % path)
    spec = data.get(mind.ANTIGRAVITY_HOOK)
    if spec is not None and not (isinstance(spec, dict) and all(
            is_ours(h) for e in ("Stop",) for h in spec.get(e) or [] if isinstance(h, dict))):
        raise SystemExit("Personal Brain: hook %r in %s isn't ours, not touching it" % (mind.ANTIGRAVITY_HOOK, path))
    # Stop is a flat list of handlers in Antigravity; the hook name groups them
    data[mind.ANTIGRAVITY_HOOK] = {"Stop": [{"type": "command", "command": hook_cmd("stop", "antigravity"),
                                             "timeout": 10}]}
    path.parent.mkdir(parents=True, exist_ok=True)
    backup(path)
    mind.write_json_atomic(path, data)
    say("Antigravity hook set in %s" % path)
    rule = mind.ANTIGRAVITY_RULE
    if (rule.exists() or rule.is_symlink()) and (rule.is_symlink() or not rule.read_text().startswith(mind.ANTIGRAVITY_RULE_HEAD)):
        raise SystemExit("Personal Brain: %s exists and isn't ours, not touching it" % rule)
    rule.parent.mkdir(parents=True, exist_ok=True)
    rule.write_text(mind.ANTIGRAVITY_RULE_HEAD)
    mind.render_context()
    say("Antigravity rule written: %s" % rule)


def uninstall_antigravity():
    path = mind.ANTIGRAVITY_HOME / "hooks.json"
    data = mind.read_json(path, None)
    if isinstance(data, dict) and antigravity_hook_present():
        backup(path)
        del data[mind.ANTIGRAVITY_HOOK]
        mind.write_json_atomic(path, data)
        say("Antigravity hook removed")
    rule = mind.ANTIGRAVITY_RULE
    if rule.is_file() and not rule.is_symlink() and rule.read_text().startswith(mind.ANTIGRAVITY_RULE_HEAD):
        rule.unlink()
        say("Antigravity rule removed")


def install_git_guard():
    """Global Git hooks (config-based, so each repository's own hooks keep running) that block personal lint files."""
    lint.install_guard()
    blocked, version = lint.verify_guard()
    if blocked:
        say("Git guard set in your global Git config and verified with %s" % version)
    else:
        say("WARNING: %s did not run the Git guard (config-based hooks need Git 2.54 or later). "
            "Personal lint files are not blocked from commits until Git is updated." % version)


def heal():
    """Daily self-check from the learner: re-add hooks another tool dropped, re-trust ours in Codex.
    If no provider has our hooks, the user uninstalled on purpose, so leave everything alone."""
    sub = lambda command: shlex.split(command)[3]
    files = {
        "Claude": (mind.CLAUDE_SETTINGS, [(e, sub(c)) for e, c, _, _ in claude_hooks()], install_claude),
        "Codex": (mind.CODEX_HOME / "hooks.json", [(e, sub(c)) for e, c, _, _ in codex_hooks()],
                  lambda: install_codex(trust=False)),
        "Cursor": (mind.CURSOR_PROJECTS.parent / "hooks.json", [("sessionStart", "start"), ("stop", "stop")], install_cursor),
    }

    def present(path, events):
        hooks = (mind.read_json(path, {}) or {}).get("hooks", {})
        flat = lambda groups: [h for g in groups for h in (g.get("hooks", [g]) if isinstance(g, dict) else [])]
        return all(any(is_ours(h, s) for h in flat(hooks.get(e) or [])) for e, s in events)

    missing = [name for name, (path, events, _) in files.items() if not present(path, events)]
    if not any(present(path, events[:1]) for path, events, _ in files.values()):
        return []  # none of our session-start hooks anywhere: uninstalled on purpose
    fixed = []
    for name in missing:
        files[name][2]()
        fixed.append("%s hooks" % name)
    if not antigravity_hook_present() or not mind.ANTIGRAVITY_RULE.exists():
        install_antigravity()
        fixed.append("Antigravity hook")
    if not lint.guard_installed():
        lint.install_guard()
        fixed.append("Git guard")
    link = mind.GROK_HOME / "rules" / "personal-brain.md"
    if not link.is_symlink():
        install_grok()
        fixed.append("Grok rule")
    if trust_codex_hooks(strict=False):
        fixed.append("Codex hook trust")
    return fixed


def tune_skill_links():
    homes = (mind.CODEX_HOME, mind.CLAUDE_SETTINGS.parent, mind.CURSOR_PROJECTS.parent, mind.GROK_HOME,
             mind.ANTIGRAVITY_HOME)
    return [home / TUNE_SKILL for home in homes]


def owns_skill_link(link):
    return link.is_symlink() and link.readlink() == mind.ENGINE / TUNE_SKILL


def check_skill_links():
    for link in tune_skill_links():
        if os.path.lexists(link) and not owns_skill_link(link):
            raise SystemExit("A different skill already uses %s. Setup stopped before changing it." % link)


def install_skill_links():
    for link in tune_skill_links():
        if not owns_skill_link(link):
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(mind.ENGINE / TUNE_SKILL, target_is_directory=True)


def uninstall_skill_links():
    for link in tune_skill_links():
        if owns_skill_link(link):
            link.unlink()


def main(cmd, args):
    if cmd == "install":
        check_skill_links()
        install_files()
        install_skill_links()
        install_claude()
        install_codex(trust="--no-trust" not in args)
        install_cursor()
        install_grok()
        install_antigravity()
        install_git_guard()
        say("installed. New chats in Claude, Codex, Cursor, Grok and Antigravity will load the brain.")
    else:
        uninstall_skill_links()
        uninstall_claude()
        uninstall_codex()
        uninstall_cursor()
        uninstall_grok()
        uninstall_antigravity()
        lint.uninstall_guard()
        say("hooks removed. The brain itself is left at %s." % mind.BRAIN)
    return 0
