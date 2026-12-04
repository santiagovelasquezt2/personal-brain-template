"""A throwaway home for one test file: temporary folders, a fake Codex, the engine installed there, and helpers.
Nothing here touches the real home folder, real repositories or a model account."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TESTS = Path(__file__).resolve().parent
SRC = TESTS.parent


class Sandbox:
    def __init__(self, name):
        self._tmp = tempfile.TemporaryDirectory(prefix="personal-brain-%s-" % name)
        self.root = Path(self._tmp.name)
        self.home = self.root / ".personal-brain"
        self.brain = self.home / "brain"
        self.engine = self.home / "engine" / "mind.py"
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        self.fake = bin_dir / "codex"
        self.fake.write_text("#!" + sys.executable + "\n" + (TESTS / "fake_codex.py").read_text().split("\n", 1)[1])
        self.fake.chmod(0o755)
        r = str(self.root)
        self.env = {
            "HOME": r, "PATH": os.pathsep.join([str(bin_dir), os.path.dirname(sys.executable), os.defpath]),
            "PERSONAL_BRAIN_HOME": str(self.home), "PERSONAL_BRAIN_CLAUDE_SETTINGS": r + "/claude.json",
            "PERSONAL_BRAIN_CODEX_HOME": r + "/codex", "PERSONAL_BRAIN_GROK_HOME": r + "/grok",
            "PERSONAL_BRAIN_CURSOR_HOME": r + "/cursor", "PERSONAL_BRAIN_ANTIGRAVITY_HOME": r + "/gemini/config",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": r + "/.gitconfig", "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
        }
        for d in ("codex", "cursor", "gemini/config"):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        self.fails = []

    # ---- results ----
    def check(self, cond, msg):
        print(("PASS " if cond else "FAIL ") + msg)
        if not cond:
            self.fails.append(msg)

    def skip(self, msg):
        print("SKIP " + msg)

    def done(self):
        print("\n%d failure(s)" % len(self.fails))
        return 1 if self.fails else 0

    # ---- processes ----
    def run(self, *args, input=None, cwd=None, **extra):
        return subprocess.run([str(a) for a in args], env=dict(self.env, **extra), capture_output=True, text=True,
                              input=input, cwd=cwd, timeout=120)

    def mind(self, *args, **kw):
        return self.run(sys.executable, self.engine, *args, **kw)

    def install(self):
        r = self.run(sys.executable, SRC / "mind.py", "install", "--no-trust")
        if r.returncode != 0:
            raise SystemExit("install failed: " + r.stdout + r.stderr)
        cfg = json.loads((self.home / "config.json").read_text())
        cfg.update(codex_bin=str(self.fake), settle_seconds=0, min_interval_seconds=0, learner_timeout_seconds=20)
        (self.home / "config.json").write_text(json.dumps(cfg))
        return r

    def config(self, **values):
        cfg = json.loads((self.home / "config.json").read_text())
        cfg.update(values)
        (self.home / "config.json").write_text(json.dumps(cfg))

    def hook(self, event, payload, provider=None, **extra):
        """Run one hook command; returns (parsed JSON output or None, completed process)."""
        args = ["hook", event] + (["--provider", provider] if provider else [])
        r = self.mind(*args, input=payload if isinstance(payload, str) else json.dumps(payload), **extra)
        try:
            return (json.loads(r.stdout) if r.stdout.strip() else None), r
        except ValueError:
            return None, r

    def git(self, cwd, *args, **extra):
        return self.run("git", "-C", cwd, *args, **extra)

    def repo(self, name):
        """A throwaway Git repository with one commit."""
        path = self.root / "repos" / name
        path.mkdir(parents=True)
        self.git(path, "init", "-q", "-b", "main")
        (path / "README.md").write_text("# %s\n" % name)
        self.git(path, "add", "-A")
        self.git(path, "commit", "-qm", "start")
        return path

    # ---- brain ----
    def write_note(self, rel, text, commit=True):
        path = self.brain / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        if commit:
            self.git(self.brain, "add", "-A")
            self.git(self.brain, "commit", "-qm", "test: " + rel)
        return path

    def learn(self, mode, transcript, session, **extra):
        """Queue a Claude session through the stop hook and wait for the background learner to finish."""
        payload = {"session_id": session, "transcript_path": str(transcript), "cwd": str(self.root)}
        self.hook("stop", payload, "claude", FAKE_MODE=mode, **extra)
        time.sleep(1)
        for _ in range(240):
            if not subprocess.run(["pgrep", "-f", str(self.engine) + " learn"], capture_output=True).stdout:
                break
            time.sleep(0.5)

    def latest_run(self):
        runs = sorted((self.home / "state" / "runs").iterdir())
        return runs[-1] if runs else None

    def log(self):
        p = self.home / "state" / "mind.log"
        return p.read_text() if p.exists() else ""


def transcript_rows(path, rows):
    """Append Claude transcript rows: ("user", text), ("ai", text), ("tool", name, input, ok)."""
    with open(path, "a") as f:
        for i, row in enumerate(rows):
            if row[0] == "user":
                o = {"type": "user", "message": {"role": "user", "content": row[1]}}
            elif row[0] == "ai":
                o = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": row[1]}]}}
            else:
                tid = "toolu_%d_%d" % (int(time.time() * 1000), i)
                f.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "tool_use", "id": tid, "name": row[1], "input": row[2]}]}}) + "\n")
                o = {"type": "user", "message": {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": tid, "content": "ok" if row[3] else "Exit code 2",
                     "is_error": not row[3]}]}}
            f.write(json.dumps(o) + "\n")
