#!/usr/bin/python3
"""Run & verify: commands that worked are marked in the digest, the learner keeps them in the project note, and the
note reaches the next chat in that folder with an instruction to run them before asking the user."""
import json
import sys

from harness import Sandbox, transcript_rows

sb = Sandbox("runverify")
sb.install()
check = sb.check
app = sb.root / "code" / "newapp"
(app / "src").mkdir(parents=True)

# a chat in a new project: one check passes, one fails, the person accepts the result
chat = sb.root / "chat.jsonl"
transcript_rows(chat, [
    ("user", "add a health endpoint to newapp"),
    ("tool", "Bash", {"command": "cd ~/code/newapp && npm test"}, True),
    ("tool", "Bash", {"command": "cd ~/code/newapp && npm run lint:strict"}, False),
    ("tool", "Bash", {"command": "cd ~/code/newapp && npm run dev & sleep 2; curl -s localhost:3000/health"}, True),
    ("ai", "Added /health. Tests pass and the endpoint answers ok."),
    ("user", "great, that works"),
])
sb.learn("runverify", chat, "c1", FAKE_FOLDER="~/code/newapp")
digest = (sb.latest_run() / "digest.md").read_text()
check('"Bash: cd ~/code/newapp && npm test [ok]"' in digest and '"Bash: cd ~/code/newapp && npm run lint:strict [failed]"' in digest,
      "the digest marks which commands passed and which failed")
prompt = (sb.latest_run() / "prompt.md").read_text()
check("## Run & verify" in prompt and "Never save a `[failed]` command" in prompt and "`[ok]` when it exited with 0" in prompt,
      "the learner is told to keep commands that worked under Run & verify")
note = sb.brain / "projects" / "newapp.md"
text = note.read_text() if note.exists() else ""
check("## Run & verify" in text and "npm test`" in text and "lint:strict" not in text,
      "the learner adds a Run & verify section for a new project, without the failed command")
check(sb.git(sb.brain, "log", "-1", "--format=%s").stdout.strip() == "Fake learn" and "learner-run:" in sb.git(sb.brain, "log", "-1", "--format=%b").stdout,
      "the section lands as a normal learner commit (undo can revert it)")

# Codex transcripts carry exit codes in the tool output
cx = sb.root / "codex.jsonl"
cx.write_text("".join(json.dumps(r) + "\n" for r in [
    {"type": "session_meta", "payload": {"source": "cli"}},
    {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command", "call_id": "a",
                                          "arguments": json.dumps({"cmd": "make check"})}},
    {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "a",
                                          "output": "Wall time: 3 seconds\nProcess exited with code 0\nOutput:\nok"}},
    {"type": "response_item", "payload": {"type": "function_call", "name": "shell", "call_id": "b",
                                          "arguments": json.dumps({"command": ["bash", "-lc", "make release"]})}},
    {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "b",
                                          "output": json.dumps({"output": "boom", "metadata": {"exit_code": 2}})}},
    {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "ok"}]}},
]))
sys.path.insert(0, str(sb.home / "engine"))
import os
os.environ.update(sb.env)
import mind
acts = [e["text"] for e in mind.parse_codex(str(cx), 0)[0] if e["role"] == "act"]
check(acts == ["exec_command: make check [ok]", "shell: make release [failed]"], "Codex exit codes mark commands too: %s" % acts)

# the next chat that touches the project gets the commands and is told to run them itself
out, _ = sb.hook("tool", {"session_id": "c2", "cwd": str(sb.root), "hook_event_name": "PreToolUse", "tool_name": "Edit",
                          "tool_input": {"file_path": str(app / "src" / "health.ts")}})
ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
check("## Run & verify" in ctx and "npm test" in ctx, "the next edit in the project loads its Run & verify commands")
start = json.loads(sb.hook("start", {})[1].stdout)["hookSpecificOutput"]["additionalContext"]
check("run the `## Run & verify` commands in the project's note" in start, "every chat is told to run them before asking the user")
sys.exit(sb.done())
