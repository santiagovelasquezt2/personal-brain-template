#!/usr/bin/python3
"""What counts as the person's message, which reply a miss is paired with, and when the replay asks the judge twice."""
import copy
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.TemporaryDirectory(prefix="personal-brain-messages-")
os.environ["PERSONAL_BRAIN_HOME"] = tmp.name
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mind
import replay

failed = []


def check(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        failed.append(name)


# messages the app wrote are not the person's
clean = mind.clean_user_text
check(clean('<ci-monitor-event>"Auto-fix pull requests" is watching PR #1') is None, "a CI monitor event is not the person")
check(clean("Note: the T3 server restarted, and this background work was cancelled") is None, "a restart note is not the person")
check(clean("Codebase and user instructions are shown below. Be sure to adhere") is None, "an instruction dump is not the person")
check(clean('<artifact-view-context artifact="x">\n{"context":{}}\n</artifact-view-context>\n\ndoes this name make sense?')
      == "does this name make sense?", "the artifact viewer's state is removed and the typed text stays")
check(clean("<command-name>/compact</command-name>\n<command-args></command-args>") is None, "/compact is not a message")
check(clean("<command-name>/model</command-name>\n<command-args>opus</command-args>") is None, "/model is not a message")
check(clean("<command-name>/tune-brain</command-name>\n<command-args>be short</command-args>")
      == "[ran skill/command /tune-brain] be short", "a skill the person ran is kept")

# each message carries the request that the reply before it answered
chat = [{"role": "user", "text": "first question", "ts": "1", "pos": 1}, {"role": "ai", "text": "long reply"},
        {"role": "user", "text": "tldr", "ts": "2", "pos": 2}, {"role": "ai", "text": "short"},
        {"role": "user", "text": "thanks, next", "ts": "3", "pos": 3}]
pairs = mind.new_pairs(chat, [])
check([p[6] for p in pairs] == ["", "first question", "tldr"], "a message carries the request its reply answered")
later = mind.new_pairs(chat[3:], [p[0] for p in pairs[:2]], "tldr")  # a later run starts at the reply; the request was saved
check(len(later) == 1 and later[0][6] == "tldr" and later[0][1] == "short", "the request survives the boundary between two runs")
check(mind.new_pairs(chat[3:], [p[0] for p in pairs[:2]])[0][6] == "", "with no saved request the field stays empty")
chat = [{"role": "user", "text": "q", "ts": "1", "pos": 1}, {"role": "ai", "text": "a long answer"}]
if clean("<command-name>/compact</command-name>"):
    chat.append({"role": "user", "text": "[ran skill/command /compact]", "ts": "2", "pos": 2})
chat.append({"role": "user", "text": "too long", "ts": "3", "pos": 3})
check(mind.new_pairs(chat, [])[-1][1] == "a long answer", "feedback after /compact is still paired with the reply")

# a miss is paired with the next reply in its chat; a message with no reply before it leaves the miss waiting
case = {"id": "k", "at": "2026-01-01 10:00:00", "path": "index.md", "rule": "r", "chat": "c1", "provider": "claude", "msg": "m1",
        "asked": "q", "feedback": "tldr", "evidence": "", "rejected": "long", "rejected_chars": 4, "accepted": None}
store = {"k": copy.deepcopy(case)}
replay.load = lambda: store
mind.write_json_atomic = lambda path, data: None
replay.complete_cases([{"chat": "c1", "msg": "m1", "ai": "long", "chars": 4}, {"chat": "c1", "msg": "m2", "ai": "", "chars": 0}], set())
check(store["k"]["accepted"] is None and "0 ready, 1 waiting" in replay.status_line(), "a message with no reply before it leaves the miss waiting")
replay.complete_cases([{"chat": "c1", "msg": "m3", "ai": "short", "chars": 5}], set())
check(store["k"]["accepted"] == "short" and "1 ready, 0 waiting" in replay.status_line(), "the next reply in the chat completes it")
store["k"]["rejected"] = ""
check("0 ready, 0 waiting" in replay.status_line() and replay.ready_cases() == [], "a case with no rejected reply is not counted as ready")
store["k"] = dict(copy.deepcopy(case), accepted="short")

# the gate replays a small drop a second time: the judge's score moves by 1 or 2 between two runs on the same rules
rounds, calls = {}, []


def fake_score(cfg, run_dir, rules, cases, tag, fresh=False):
    calls.append(tag)
    value = rounds[tag]
    return (value[0], value[1]) if isinstance(value, tuple) else (value, False)


replay.score = fake_score
mind.git = lambda *a, **k: type("R", (), {"stdout": "old rules", "returncode": 0})()
mind.read_text = lambda p: "new rules"
for name, first, second, want in (
        ("a drop of 1 that the second replay does not repeat", (13, 12), (13, 13), "pass"),
        ("a drop of 1 that the second replay repeats", (13, 12), (13, 12), "reject"),
        ("a drop on one saved miss that repeats", (1, 0), (1, 0), "reject"),
        ("a large drop", (13, 9), None, "reject"),
        ("a large drop against a saved score that was a lucky one", ((14, True), 10), (11, 11), "pass"),
        ("a clear drop against a saved score", ((14, True), 5), None, "reject"),
        ("a higher score", (11, 13), None, "pass"),
        ("an equal score", (12, 12), None, "pass")):
    del calls[:]
    rounds.update({"old": first[0], "new": first[1]})
    if second:
        rounds.update({"old-2": second[0], "new-2": second[1]})
    verdict, note, _ = replay.gate({}, None, ["index.md"])
    again = calls == ["old", "new", "old-2", "new-2"]
    check(verdict == want and again == bool(second) and ("replayed again" in note) == bool(second),
          "%s gives %s%s" % (name, want, " after a second replay" if second else " at once"))

# end to end, two learner runs on one chat: the pushback arrives in a later run than the request it is about
import json
import subprocess
import time

from harness import Sandbox, transcript_rows

sb = Sandbox("messages")
sb.install()
RULE = "Prefer short answers that lead with the result"
sb.write_note("index.md", (sb.brain / "index.md").read_text().replace("## How I work\n", "## How I work\n\n- %s.\n" % RULE))
state = sb.home / "state"
path = sb.root / "chat-a.jsonl"
transcript_rows(path, [("user", "explain the rollback steps")])
sb.learn("none", path, "a")
check(json.loads((state / "asked.json").read_text()) == {"claude:a": "explain the rollback steps"}, "a run saves the chat's last request")
transcript_rows(path, [("ai", "Here is the full background. " * 40), ("user", "too long again, shorter please")])
sb.learn("repeat", path, "a", FAKE_RULE="- " + RULE)
cases = list(json.loads((state / "replay_cases.json").read_text()).values())
check(len(cases) == 1 and cases[0]["asked"] == "explain the rollback steps" and cases[0]["rejected"].startswith("Here is the full"),
      "the saved miss holds the request from the earlier run: %s" % [c.get("asked") for c in cases])


# a Codex chat that the app moved to archived_sessions is read from where the last run stopped
def codex_rows(path, rows):
    with open(path, "a") as f:
        for role, text in rows:
            kind = "input_text" if role == "user" else "output_text"
            f.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": role,
                                                                     "content": [{"type": kind, "text": text}]}}) + "\n")


def learn_codex(path, session):
    sb.hook("stop", {"session_id": session, "transcript_path": str(path), "cwd": str(sb.root)}, "codex", FAKE_MODE="none")
    time.sleep(1)
    for _ in range(240):
        if not subprocess.run(["pgrep", "-f", str(sb.engine) + " learn"], capture_output=True).stdout:
            break
        time.sleep(0.5)


def digests():
    return "".join((d / "digest.md").read_text() for d in sorted((state / "runs").iterdir()) if (d / "digest.md").exists())


live = sb.root / "codex" / "sessions" / "2026" / "01" / "02" / "rollout-moved.jsonl"
live.parent.mkdir(parents=True)
live.write_text(json.dumps({"type": "session_meta", "payload": {"source": "cli"}}) + "\n")
codex_rows(live, [("user", "from now on deploy only from main"), ("assistant", "Noted.")])
learn_codex(live, "moved")
archive = sb.root / "codex" / "archived_sessions"
archive.mkdir()
live.rename(archive / live.name)
codex_rows(archive / live.name, [("user", "and tag each release")])
learn_codex(live, "moved")  # the queue still names the old path
text = digests()
check(text.count("deploy only from main") == 1 and text.count("and tag each release") == 1,
      "the moved chat is learned once: old message %d time(s), new message %d time(s)"
      % (text.count("deploy only from main"), text.count("and tag each release")))
check("no parser or transcript" not in sb.log(), "the moved chat is found")

sys.exit(1 if failed or sb.fails else 0)
