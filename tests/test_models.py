#!/usr/bin/python3
"""Model tracking across parsers, model-shift detection, retired-model replay filtering, and unhobbling context."""
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from harness import Sandbox

tmp = tempfile.TemporaryDirectory(prefix="personal-brain-models-")
os.environ["PERSONAL_BRAIN_HOME"] = tmp.name
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mind
import replay

failed = []


def check(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        failed.append(name)


def jl(path, rows):
    Path(path).write_text("".join(json.dumps(r) + "\n" for r in rows))
    return str(path)


root = Path(tmp.name)

# 1. model extraction across Claude, Codex (including mid-chat switch and resumed offset), Antigravity, Grok
cl = jl(root / "claude.jsonl", [
    {"type": "user", "message": {"role": "user", "content": "q1"}},
    {"type": "assistant", "message": {"role": "assistant", "model": "claude-opus-4-8",
                                      "content": [{"type": "text", "text": "old reply"}]}},
    {"type": "user", "message": {"role": "user", "content": "q2"}},
    {"type": "assistant", "message": {"role": "assistant", "model": "claude-opus-5-5",
                                      "content": [{"type": "text", "text": "new reply"}]}},
    {"type": "user", "message": {"role": "user", "content": "q3"}},
])
pairs = mind.new_pairs(mind.parse_claude(cl, 0)[0], [])
check([p[7] for p in pairs] == ["", "claude-opus-4-8", "claude-opus-5-5"],
      "Claude extracts model per reply across a mid-chat switch: %s" % [p[7] for p in pairs])

cx = jl(root / "codex.jsonl", [
    {"type": "session_meta", "payload": {"source": "cli"}},
    {"type": "turn_context", "payload": {"model": "gpt-6.3-astra"}},
    {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}},
    {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "done"}]}},
    {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "ok"}]}},
])
cx_entries, _, _ = mind.parse_codex(cx, 0)
check([p[7] for p in mind.new_pairs(cx_entries, [])] == ["", "gpt-6.3-astra"], "Codex extracts model from turn_context")
offset = Path(cx).read_text().index('"role": "assistant"') - 60
resumed_pairs = mind.new_pairs(mind.parse_codex(cx, offset)[0], [])
check(resumed_pairs and resumed_pairs[0][7] == "" and mind.chat_model("codex", cx) == "gpt-6.3-astra",
      "chat_model fills in Codex model when incremental parsing resumes past turn_context")

ag = jl(root / "ag.jsonl", [
    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "<USER_REQUEST>go</USER_REQUEST>"},
    {"source": "MODEL", "type": "PLANNER_RESPONSE", "model": "gemini-4-neon-xhigh", "content": "ok"},
    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "<USER_REQUEST>next</USER_REQUEST>"},
])
check([p[7] for p in mind.new_pairs(mind.parse_antigravity(ag, 0)[0], [])] == ["", "gemini-4-neon-xhigh"],
      "Antigravity extracts model from PLANNER_RESPONSE")

gdir = root / "grok_s"
gdir.mkdir()
(gdir / "summary.json").write_text(json.dumps({"current_model_id": "grok-4.7"}))
gk = jl(gdir / "chat_history.jsonl", [
    {"type": "user", "content": "<user_query>hi</user_query>"},
    {"type": "assistant", "content": "yo"},
    {"type": "user", "content": "<user_query>thanks</user_query>"},
])
check([p[7] for p in mind.new_pairs(mind.parse_grok(gk, 0)[0], [])] == ["", "grok-4.7"],
      "Grok extracts model from summary.json")

# 2. outcome_report By model, model_shifts (real shift vs one-off experiment), and retired-model replay filtering
mind.STATE.mkdir(parents=True, exist_ok=True)
mind.BRAIN.mkdir(parents=True, exist_ok=True)
(mind.BRAIN / "index.md").write_text("# Personal Brain\n\n## Every reply\n- Keep it short.\n\n## How I work\n\n## Map\n")
day = datetime.now().strftime("%Y-%m-%d")


def write_replies(rows):
    mind.REPLIES.write_text("".join(json.dumps(r) + "\n" for r in rows))


# one-off experiment (25 old + 2 new) is NOT a model shift
write_replies([{"day": day, "provider": "claude", "model": "claude-opus-4-8", "chat": "c", "msg": "o%d" % i, "chars": 900}
               for i in range(25)] +
              [{"day": day, "provider": "claude", "model": "claude-opus-5-5", "chat": "c", "msg": "e%d" % i, "chars": 400}
               for i in range(2)])
check(mind.model_shifts() == [], "a 2-reply experiment does not trigger a model shift")

# real upgrade (20 old + 30 new): detected as shift AND retires old model from replay
rows = ([{"day": day, "provider": "claude", "model": "claude-opus-4-8", "chat": "c1", "msg": "old%d" % i, "chars": 1200}
         for i in range(20)] +
        [{"day": day, "provider": "claude", "model": "claude-opus-5-5", "chat": "c2", "msg": "new%d" % i, "chars": 450}
         for i in range(30)])
write_replies(rows)
mind.MISS_HISTORY.write_text(json.dumps({"at": day + " 10:00:00", "path": "index.md", "rule": "Keep it short.",
                                         "evidence": "tldr", "run": "r1", "provider": "claude",
                                         "model": "claude-opus-4-8", "chat": "c1", "msg": "old0", "chars": 1200}) + "\n")
shifts = mind.model_shifts()
check(shifts == [("claude", "claude-opus-4-8", "claude-opus-5-5")], "model shift detected after upgrade: %s" % shifts)
report = mind.outcome_report()
check("By model:" in report and "claude-opus-4-8 1 of 20 (5%)" in report and "claude-opus-5-5 0 of 30 (0%)" in report
      and "Model shift: claude moved from claude-opus-4-8 to claude-opus-5-5" in report,
      "outcome_report includes per-model miss rates and model shift: %s" % report)
check("(claude-opus-4-8 reply of 1200 characters" in mind.miss_history_report(),
      "miss_history_report names the model that missed")

# replay skips retired-model cases while keeping active-model and legacy (no-model) cases
cases = {
    "old": {"id": "old", "at": day + " 09:00:00", "path": "index.md", "rule": "r", "chat": "c1", "provider": "claude",
            "model": "claude-opus-4-8", "msg": "old0", "asked": "q", "feedback": "tldr", "evidence": "",
            "rejected": "long", "rejected_chars": 1200, "accepted": "short", "accepted_chars": 400},
    "new": {"id": "new", "at": day + " 10:00:00", "path": "index.md", "rule": "r", "chat": "c2", "provider": "claude",
            "model": "claude-opus-5-5", "msg": "new0", "asked": "q", "feedback": "tldr", "evidence": "",
            "rejected": "long", "rejected_chars": 1000, "accepted": "short", "accepted_chars": 400},
    "leg": {"id": "leg", "at": day + " 08:00:00", "path": "index.md", "rule": "r", "chat": "c0", "provider": "claude",
            "msg": "leg0", "asked": "q", "feedback": "tldr", "evidence": "",
            "rejected": "long", "rejected_chars": 1000, "accepted": "short", "accepted_chars": 400},
}
mind.write_json_atomic(replay.CASES, cases)
ready_ids = [c["id"] for c in replay.ready_cases()]
check(ready_ids == ["leg", "new"], "replay retires old-model cases and keeps active + legacy ones: %s" % ready_ids)
check("2 ready (1 from retired models skipped), 0 waiting" in replay.status_line(),
      "replay status_line reports skipped retired-model cases: %s" % replay.status_line())

# 3. end-to-end sandbox: status context budget, model persistence through learner, and unhobbling prompts
sb = Sandbox("models-e2e")
sb.install()
idx = (sb.brain / "index.md").read_text().replace("## How I work", "## Every reply\n- Lead with the answer.\n\n## How I work", 1)
sb.write_note("index.md", idx)
status_out = sb.mind("status").stdout
check("context:  index.md " in status_out and "Every reply " in status_out,
      "status shows index.md and Every reply budget usage")
chat = sb.root / "c.jsonl"
jl(chat, [
    {"type": "user", "message": {"role": "user", "content": "explain deploy"}},
    {"type": "assistant", "message": {"role": "assistant", "model": "claude-opus-5-5",
                                      "content": [{"type": "text", "text": "Here is a very long reply. " * 20}]}},
    {"type": "user", "message": {"role": "user", "content": "shorter please"}},
])
sb.learn("repeat", chat, "m1", FAKE_RULE="- Lead with the answer.", FAKE_MESSAGE="shorter please")
saved_replies = [json.loads(l) for l in (sb.home / "state" / "replies.jsonl").read_text().splitlines() if l.strip()]
saved_cases = list(json.loads((sb.home / "state" / "replay_cases.json").read_text()).values())
check(saved_replies and saved_replies[-1].get("model") == "claude-opus-5-5",
      "learner saves model in replies.jsonl: %s" % saved_replies[-1:])
check(saved_cases and saved_cases[0].get("model") == "claude-opus-5-5",
      "learner saves model in replay_cases.json: %s" % saved_cases)

lp = (sb.home / "engine" / "learner_prompt.md").read_text()
cp = (sb.home / "engine" / "cleanup_prompt.md").read_text()
check("model-weakness patches" in lp and "Unhobble every file" in cp and "Model shift" in cp,
      "prompts carry unhobbling and model-shift audit rules")

sys.exit(1 if failed or sb.fails else 0)
