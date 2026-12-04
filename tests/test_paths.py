#!/usr/bin/python3
"""Load notes by path: a note's `paths:` frontmatter puts it into the chat when the work touches those folders."""
import json

import sys
import time

from harness import Sandbox

sb = Sandbox("paths")
sb.install()
check, hook = sb.check, sb.hook
claude = json.loads((sb.root / "claude.json").read_text())["hooks"]
codex = json.loads((sb.root / "codex" / "hooks.json").read_text())["hooks"]
check(any(h["command"].endswith("hook load") for g in claude["SessionStart"] for h in g["hooks"])
      and any(g.get("matcher", "").startswith("Read|Edit") and g["hooks"][0]["command"].endswith("hook tool")
              for g in claude["PreToolUse"]),
      "Claude gets a session-start loader and a PreToolUse loader for file and shell tools")
check(any(h["command"].endswith("hook load --provider codex") for g in codex["SessionStart"] for h in g["hooks"])
      and codex["PostToolUse"][0]["hooks"][0]["command"].endswith("hook tool --provider codex"),
      "Codex gets a session-start loader and a PostToolUse loader")
check(sum(h["command"].endswith("hook start") for g in claude["SessionStart"] for h in g["hooks"]) == 1,
      "the existing start hook is kept, not replaced by the loader")

work = sb.root / "work" / "demo"
(work / "src").mkdir(parents=True)
sb.write_note("projects/demo.md", '---\npaths: ["~/work/demo/**"]\n---\n# Demo\n\n## Run & verify\n- `make check`\n'
              "- Never touch the vendored folder.\n")
sb.write_note("topics/editor.md", "---\npaths:\n  - ~/work/editor\n  - '~/notes/*.txt'\n---\n# Editor\n- Autosave stays on.\n")
sb.write_note("topics/broad.md", '---\npaths: ["~/**", "/**", "relative/**"]\n---\n# Broad\n- Never loaded.\n')
sb.write_note("topics/plain.md", "# Plain\n- No frontmatter, only the Map.\n")
SID = 0


def payload(**kw):
    global SID
    SID += 1
    return dict({"session_id": "s%d" % SID, "cwd": str(sb.root)}, **kw)


def ctx(out):
    return ((out or {}).get("hookSpecificOutput") or {}).get("additionalContext", "")


# folder: the session starts inside a mapped folder
out, r = hook("load", payload(cwd=str(work / "src"), hook_event_name="SessionStart"))
text = ctx(out)
check(out and out["hookSpecificOutput"]["hookEventName"] == "SessionStart" and "Never touch the vendored folder" in text
      and "projects/demo.md" in text and "---\npaths" not in text, "a session started in a mapped folder gets the note body")
check("brain/projects/demo.md" not in text, "the loaded text does not look like an open of the note (opens stay separate)")
out, _ = hook("load", payload(cwd=str(sb.root / "work" / "demo-old"), hook_event_name="SessionStart"))
check(out is None, "a sibling folder whose name only starts the same does not load the note")
out, _ = hook("load", payload(cwd=str(sb.root / "work" / "editor"), hook_event_name="SessionStart"))
check("Autosave stays on" in ctx(out), "a block-list frontmatter and a plain folder match")

# file: a read or edit inside a mapped folder from a chat that started elsewhere (how T3 scratch chats work)
p = payload(hook_event_name="PreToolUse", tool_name="Read", tool_input={"file_path": str(work / "src" / "a.py")})
out, _ = hook("tool", p)
check(out and out["hookSpecificOutput"]["hookEventName"] == "PreToolUse" and "Never touch the vendored folder" in ctx(out),
      "Claude: reading a file in a mapped folder loads the note before the tool runs")
out, _ = hook("tool", dict(p, tool_input={"file_path": str(work / "src" / "b.py")}))
check(out is None, "the same session does not get the same note twice")
for command in ("cd ~/work/demo && make check", "make -C %s/work/demo test" % sb.root, "ls $HOME/work/demo/src"):
    out, _ = hook("tool", payload(hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": command}))
    check("projects/demo.md" in ctx(out), "a shell command that names the folder loads the note: %s" % command)
out, _ = hook("tool", payload(hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": "ls ~/work/demo-old"}))
check(out is None, "a shell command naming a different folder loads nothing")
out, _ = hook("tool", payload(hook_event_name="PreToolUse", tool_name="Read", tool_input={"file_path": str(sb.root / "notes" / "a.txt")}))
check("Autosave stays on" in ctx(out), "a file glob with a wildcard matches")
patch = "*** Begin Patch\n*** Update File: src/a.py\n@@\n-x\n+y\n*** End Patch\n"
out, _ = hook("tool", payload(hook_event_name="PostToolUse", tool_name="apply_patch", cwd=str(work),
                              tool_input={"command": patch}), "codex")
check(out and out["hookSpecificOutput"]["hookEventName"] == "PostToolUse" and "projects/demo.md" in ctx(out),
      "Codex: a patch to a file in a mapped folder loads the note after the call")
out, _ = hook("tool", payload(hook_event_name="PreToolUse", tool_name="Read", tool_input={"file_path": "/etc/hosts"}))
check(out is None, "files outside every mapped folder load nothing")
check(all("Never loaded" not in ctx(hook("load", payload(cwd=c))[0]) for c in (str(sb.root), "/", str(sb.root / "relative"))),
      "globs that cover the home folder, the disk or a relative path are ignored")

# Cursor CLI: folder notes come with its sessionStart context; the app and T3's Cursor provider use the rule file
cur = {"cursor_version": "1", "hook_event_name": "sessionStart", "conversation_id": "c1", "workspace_roots": [str(work)]}
out, _ = hook("start", cur, "cursor", CURSOR_INVOKED_AS="cursor-agent")
check("Never touch the vendored folder" in (out or {}).get("additional_context", ""), "Cursor CLI: the folder note arrives at session start")
out, _ = hook("tool", dict(cur, tool_input={"file_path": str(work / "a.py")}))
check(out is None, "Claude's hooks run by Cursor stay silent")

# quiet where output is ignored or harmful, and never fails on junk
t = time.time()
out, r = hook("tool", "not json")
check(out is None and r.returncode == 0 and r.stdout == "" and time.time() - t < 2, "junk input: silent, exit 0, fast")
for env in ({"MIND_LEARNER": "1"}, {"GROK_HOOK_EVENT": "session_start"}):
    out, _ = hook("load", payload(cwd=str(work)), **env)
    check(out is None, "silent with %s" % list(env))

# fallback for assistants without hooks: the rendered context lists the folders
sb.mind("render")
context = (sb.home / "state" / "context.md").read_text()
check("## Notes by folder" in context and "- ~/work/demo: projects/demo.md" in context and "Broad" not in context
      and "topics/plain.md" not in context.split("## Notes by folder")[1], "rendered context lists each mapped folder and its note")
check("- ~/notes, ~/work/editor: topics/editor.md" in context, "a wildcard glob shows the folder it starts from")

# measurable: loads are counted apart from opens
loads = [json.loads(l) for l in (sb.home / "state" / "path_loads.jsonl").read_text().splitlines()]
check({l["via"] for l in loads} == {"folder", "file"} and all(l["session"] for l in loads), "each load is logged with how it was triggered")
status = sb.mind("status").stdout
section = status.split("notes loaded by folder or file")[1].split("\n\n")[0]
check("projects/demo.md: claude" in section and "codex 1 session(s)" in section, "status shows the loads per note and assistant")
listing = sb.run(sys.executable, "-c", "import sys; sys.path.insert(0, %r); import mind; print(mind.brain_listing(mind.BRAIN))"
                 % str(sb.home / "engine")).stdout
check("projects/demo.md" in listing and ": Demo" in listing and ": ---" not in listing, "the learner's file list skips frontmatter")
sys.exit(sb.done())
