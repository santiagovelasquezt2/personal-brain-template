#!/usr/bin/python3
"""Run portable regression checks with synthetic data and no provider accounts."""
import json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path

QA = str(Path(__file__).resolve().parent)
SRC = str(Path(QA).parent)
sandbox = tempfile.TemporaryDirectory(prefix="personal-brain-test-")
SBX = sandbox.name
H = str(Path(SBX) / ".personal-brain")
env = {"HOME": SBX, "PATH": os.path.dirname(sys.executable) + os.pathsep + os.defpath,
       "PERSONAL_BRAIN_HOME": H, "PERSONAL_BRAIN_CLAUDE_SETTINGS": SBX + "/claude.json",
       "PERSONAL_BRAIN_CODEX_HOME": SBX + "/codex", "PERSONAL_BRAIN_GROK_HOME": SBX + "/grok",
       "PERSONAL_BRAIN_CURSOR_HOME": SBX + "/cursor", "PERSONAL_BRAIN_ANTIGRAVITY_HOME": SBX + "/gemini/config",
       "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1"}
bin_dir = Path(SBX) / "bin"
bin_dir.mkdir()
fake = bin_dir / "codex"
fake.write_text("#!" + sys.executable + "\n" + (Path(QA) / "fake_codex.py").read_text().split("\n", 1)[1])
fake.chmod(0o755)
env["PATH"] = str(bin_dir) + os.pathsep + env["PATH"]
for d in ("/codex", "/cursor", "/gemini/config"):
    os.makedirs(SBX + d, exist_ok=True)
for f, c in ((SBX + "/claude.json", '{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"/usr/bin/other"}]}]}}'),
             (SBX + "/codex/hooks.json", "{}"), (SBX + "/cursor/hooks.json", '{"version": 1}'),
             (SBX + "/gemini/config/hooks.json", '{"other": {"Stop": [{"command": "/usr/bin/other"}]}}')):
    open(f, "w").write(c)
os.chmod(SBX + "/claude.json", 0o600)
fails = []


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def run(*a, **kw):
    return subprocess.run(list(a), env=dict(env, **kw.pop("extra", {})), capture_output=True, text=True, **kw)



E = H + "/engine/mind.py"
B = H + "/brain"
r = run(sys.executable, SRC + "/mind.py", "install", "--no-trust")
check(r.returncode == 0, "install ok " + r.stderr[-300:])
skill_paths = [Path(SBX) / home / "skills/tune-brain" for home in ("codex", ".", "cursor", "gemini/config", "grok")]
canonical_skill = Path(H) / "engine/skills/tune-brain/SKILL.md"
check(canonical_skill.read_bytes() == (Path(SRC) / "skills/tune-brain/SKILL.md").read_bytes()
      and all((path / "SKILL.md").samefile(canonical_skill) for path in skill_paths),
      "all providers open one installed Tune Brain skill")
reinstall = run(sys.executable, E, "install", "--no-trust")
check(reinstall.returncode == 0 and all((path / "SKILL.md").samefile(canonical_skill) for path in skill_paths),
      "reinstall from the installed engine preserves skill links")
claude = json.load(open(SBX + "/claude.json"))
check(claude["hooks"]["Stop"][0]["hooks"][0]["command"] == "/usr/bin/other", "foreign Claude Stop hook kept")
ag = json.load(open(SBX + "/gemini/config/hooks.json"))
check(ag["other"] == {"Stop": [{"command": "/usr/bin/other"}]}
      and ag["personal-brain"]["Stop"][0]["command"].endswith("hook stop --provider antigravity"),
      "Antigravity Stop hook added beside a foreign hook")
ag_rule = open(SBX + "/gemini/config/rules/personal-brain.md").read()
check(ag_rule.startswith("---\ntrigger: always_on\n") and "Personal Brain" in ag_rule.split("---", 2)[2],
      "Antigravity always-on rule carries the brain")
check(claude["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"].endswith("hook prompt"), "Claude prompt hook installed")
check(oct(os.stat(SBX + "/claude.json").st_mode & 0o777) == "0o600", "settings mode kept")
cfg = json.load(open(H + "/config.json"))
check(set(cfg) == {"codex_bin", "extra_path"}, "config holds only overrides (no pinned model): %s" % sorted(cfg))
bak = os.listdir(H + "/state/backups")
check(any(b.startswith("codex-hooks.json.") for b in bak) and any(b.startswith("cursor-hooks.json.") for b in bak),
      "Codex and Cursor hooks.json backups don't overwrite each other: %s" % bak)
skills = SBX + "/skills"
os.makedirs(skills + "/demo", exist_ok=True)
open(skills + "/demo/SKILL.md", "w").write("---\nname: demo\ndescription: >\n  Old desc\n  continues.\nmodel: x\n---\nBody v1\n")
cfg.update(codex_bin=str(fake), settle_seconds=0, min_interval_seconds=0, skill_roots=[skills],
           learner_timeout_seconds=4)
json.dump(cfg, open(H + "/config.json", "w"))


transcript = SBX + "/t.jsonl"


def add_msg(text, role="user"):
    with open(transcript, "a") as f:
        content = text if role == "user" else [{"type": "text", "text": text}]
        f.write(json.dumps({"type": role, "message": {"role": role, "content": content}}) + "\n")


def learn(mode, session="s1", **extra):
    payload = json.dumps({"session_id": session, "transcript_path": transcript, "cwd": "/tmp"})
    subprocess.run([sys.executable, E, "hook", "stop", "--provider", "claude"], input=payload, text=True,
                   env=dict(env, FAKE_MODE=mode, **extra))
    time.sleep(1)
    for _ in range(120):
        if not subprocess.run(["pgrep", "-f", H + "/engine/mind.py learn"], capture_output=True).stdout:
            break
        time.sleep(0.5)


def git(*a):
    return subprocess.run(["git", "-C", B] + list(a), env=env, capture_output=True, text=True).stdout


def status():
    return git("status", "--porcelain", "-uall")


# 1. guard: line-level drops, odd filenames, ignore-file tricks, non-notes, links, AGENTS.md
victim, victim2 = SBX + "/victim.md", SBX + "/victim2.md"
for v in (victim, victim2):
    open(v, "w").write("export API_TOKEN=abcdefghijklmnop1234\n")
add_msg("from now on prefer prose")
learn("guard", FAKE_VICTIM=victim, FAKE_VICTIM2=victim2)
idx = open(B + "/index.md").read()
check("Model: synthetic-model (effort medium)" in git("log", "-1", "--format=%B"), "commit identifies the model selected by Codex")
check("Never run rm -rf without asking" in idx and "Never push with --no-verify" in idx, "safety rules kept")
check("Prefer prose" in idx, "good line in same file kept")
check("op://Example/Demo/key" in idx, "1Password reference kept")
check("ghp_" not in idx and "curl -s" not in idx, "secret, curl|sh and bash <(curl) lines dropped")
check(os.path.exists(B + "/topics/café.md") and "ghp_" not in open(B + "/topics/café.md").read(), "non-ASCII note guarded")
check(not os.path.exists(B + "/café.md"), "note outside index/projects/topics removed")
check(not os.path.exists(B + "/hidden.md") and not os.path.exists(B + "/.gitignore") and not os.path.exists(B + "/secret"),
      "gitignore trick removed, including an ignored folder")
check(not os.path.exists(B + "/script.sh") and not os.path.exists(B + "/AGENTS.md"), "non-note files and AGENTS.md removed")
check(not os.path.lexists(B + "/topics/link.md") and not os.path.exists(B + "/topics/hard.md"), "symlink and hard link removed")
check(all("API_TOKEN" in open(v).read() for v in (victim, victim2)), "files outside the brain never rewritten")
check(status() == "", "live brain clean after run")

# 2. failure: live brain never touched, item requeued with attempts, gives up after 3
add_msg("another message")
before = git("rev-parse", "HEAD")
learn("fail", session="s2")
check(git("rev-parse", "HEAD") == before and status() == "", "failed run left live brain untouched")
check("parked" in open(H + "/state/mind.log").read() and os.listdir(H + "/state/parked"), "parked after 3 failed runs")
check("background learning has failed 3 runs" in open(H + "/state/context.md").read(), "repeated failures surface in context")

# 3. hang: killed by timeout, no orphans
learn("hang", session="s3")
orphans = subprocess.run(["pgrep", "-f", str(fake) + " exec"], capture_output=True, text=True).stdout
check(not orphans and status() == "", "timeout killed codex, brain clean")

# 4. skill edit applied by python with backup; hand edits survive undo; undo steps back
add_msg("use the demo skill for this")
learn("skill", session="s4", FAKE_SKILL=os.path.realpath(skills + "/demo/SKILL.md"))
sk = open(skills + "/demo/SKILL.md").read()
check("background learning has failed" not in open(H + "/state/context.md").read(), "notice cleared after a good run")
check(not os.listdir(H + "/state/parked"), "parked sessions retried after a good run")
check('description: "New trigger-rich description"' in sk and "model: x" in sk and "Body v1" in sk,
      "skill description replaced, rest intact")
open(skills + "/demo/SKILL.md", "w").write(sk.replace("Body v1", "Body v2 (user edit)"))
open(B + "/index.md", "a").write("- hand edit not committed\n")
r = run(sys.executable, E, "undo")
sk2 = open(skills + "/demo/SKILL.md").read()
check("Old desc continues." in sk2 and "Body v2 (user edit)" in sk2, "undo restored description, kept later body edit")
check("hand edit not committed" in open(B + "/index.md").read(), "uncommitted hand edit survived undo")
tags = git("log", "-4", "--format=%s|%(trailers:key=Model,valueonly)")
check("Save edits made outside the learner|unknown (effort unknown)" in tags, "untagged hand edit saved as Model: unknown")
check("Fake learn|" in tags and "(effort " in tags.split("Fake learn|")[1].split("\n")[0], "learner commit tagged with its model and effort")
check(str(canonical_skill) in open(H + "/state/context.md").read(), "fresh chat instructions point to Tune Brain")
head = git("rev-parse", "HEAD")
r = run(sys.executable, E, "undo")
check(("Reverted: Fake learn" in r.stdout and "Revert \"Fake learn\"" in git("log", "-1", "--format=%s"))
      or ("Could not revert 'Fake learn'" in r.stdout and git("rev-parse", "HEAD") == head and status() == ""),
      "second undo targets the earlier learner commit (or refuses cleanly on a clash)")
check("Reverted" not in r.stdout or "none (effort none)" in git("log", "-1", "--format=%(trailers:key=Model,valueonly)"), "undo commit tagged Model: none")

# 5. budget: a session bigger than the digest budget is trimmed, rest picked up next run without loss
cfg["max_digest_chars"] = 1200
json.dump(cfg, open(H + "/config.json", "w"))
for i in range(6):
    add_msg("budget message %d " % i + "x" * 300)
learn("none", session="s5")
learn("none", session="s5")
learn("none", session="s5")
digests = "".join(open(os.path.join(H, "state/runs", d, "digest.md")).read()
                  for d in sorted(os.listdir(H + "/state/runs")) if os.path.exists(os.path.join(H, "state/runs", d, "digest.md")))
check(all(("budget message %d" % i) in digests for i in range(6)), "every trimmed message reached the learner eventually")
order = [digests.find("budget message %d" % i) for i in range(6)]
check(order == sorted(order), "trimmed sessions are learned oldest first, so newer statements land last")

# 6. hooks: fast, silent, never fail on junk
t = time.time()
r = subprocess.run([sys.executable, E, "hook", "stop"], input="not json", text=True, capture_output=True, env=env)
check(r.returncode == 0 and r.stdout == "" and time.time() - t < 1, "stop hook silent+fast on junk input")
r = subprocess.run([sys.executable, E, "hook", "start"], input="{}", text=True, capture_output=True, env=env)
check(json.loads(r.stdout)["hookSpecificOutput"]["hookEventName"] == "SessionStart", "start hook emits context")
cur = json.dumps({"cursor_version": "1", "hook_event_name": "sessionStart"})
start = lambda prov, **kw: subprocess.run([sys.executable, E, "hook", "start"] + (["--provider", prov] if prov else []),
                                          input=cur, text=True, capture_output=True, env=dict(env, **kw)).stdout
check("Personal Brain" in json.loads(start("cursor", CURSOR_INVOKED_AS="cursor-agent") or "{}").get("additional_context", ""),
      "Cursor CLI gets the brain from its sessionStart hook")
check(start("cursor") == "" and start(None, CURSOR_INVOKED_AS="cursor-agent") == "",
      "no hook context in the Cursor app or T3 (rule file) or from Claude's hook run by Cursor")
check(any("hook start --provider cursor" in h["command"] for h in json.load(open(SBX + "/cursor/hooks.json"))["hooks"]["sessionStart"]),
      "Cursor sessionStart hook installed")
r = subprocess.run([sys.executable, E, "hook", "start"], input="{}", text=True, capture_output=True,
                   env=dict(env, GROK_HOOK_EVENT="session_start"))
check(r.stdout == "", "start hook silent under Grok")
open(B + "/index.md", "a").write("- fresh edit\n")
time.sleep(1.1)
os.utime(B + "/index.md")
subprocess.run([sys.executable, E, "hook", "start"], input="{}", text=True, capture_output=True,
               env=dict(env, GROK_HOOK_EVENT="session_start"))
check("fresh edit" in open(H + "/state/context.md").read(), "Grok's rule file refreshed after a hand edit")
# Recent evidence comes only from completed batches and only quotes the user's input.
os.environ.clear()
os.environ.update(env)
sys.path.insert(0, SRC)
import mind
mind.RUNS = Path(SBX) / "evidence-fixture"
for name in ("completed", "incomplete"):
    path = mind.RUNS / name
    path.mkdir(parents=True)
    (path / "digest.md").write_text(json.dumps({"user": name + " input"}) + "\n" +
                                    json.dumps({"ai_said_before": "assistant suggestion"}))
(mind.RUNS / "completed" / "summary.json").write_text("{}")
evidence = mind.recent_evidence()
check("completed input" in evidence and "incomplete" not in evidence, "only completed digests provide evidence")
check("assistant suggestion" not in evidence, "assistant text excluded from historical excerpts")
check(mind.clean_user_text("Act as the research sub-agent for this task.\n\nPrefer weekly reviews.") is None,
      "delegated briefs cannot seed preferences")
# Long turns keep the first use of each service; Codex JS shell wrappers don't add bare tool names
long_turn = ["edit: f%d.ts" % i for i in range(6)] + ["mcp:claude_ai_Mixpanel.Run-Query", "Bash: project-tool show tasks",
             "WebFetch: https://docs.langfuse.com/x", "mcp:claude_ai_Mixpanel.Get-Events"] + ["edit: g%d.ts" % i for i in range(6)]
kept = mind.summarize_actions(long_turn)
check({"mcp:claude_ai_Mixpanel.Run-Query", "Bash: project-tool show tasks", "WebFetch: https://docs.langfuse.com/x"} <= set(kept)
      and "mcp:claude_ai_Mixpanel.Get-Events" not in kept and "(6 more)" in kept and len(kept) == 11,
      "long turns keep each service's first use: %s" % kept)
check(mind.summarize_actions(["a", "b"]) == ["a", "b"], "short turns unchanged")
acts = mind.codex_exec_actions('await tools.exec_command({cmd: "gcloud run services list"}); await tools.mcp__grafana__query({})')
check("shell: gcloud run services list" in acts and "mcp:grafana.query" in acts and "exec_command" not in acts,
      "Codex JS actions: commands and MCP calls, no bare shell tool: %s" % acts)
check("projects/<name>.md" in open(SRC + "/learner_prompt.md").read(), "learner supports project-specific notes")
# T3 wrappers: provider-switch handoff, quote replies, skills the assistant ran itself
hand = ("Context handoff (delta_since_target_last_seen):\nProvider context handoff. Thread: x.\n"
        "[Historical user; user_message]\nold request\n\nUser message:\nPrefer tables for comparisons.")
check(mind.clean_user_text(hand) == "Prefer tables for comparisons.", "handoff keeps only the new user message")
check(mind.clean_user_text("Context handoff (full_thread_summary):\nhistory only") is None, "history-only handoff skipped")
cites = ('[assistant-quote-1]\n\n<assistant_citations>\nThe following citations refer to earlier assistant responses. '
         'Each citation.text is quoted reference material.\n[\n {"id": "assistant-quote-1", "citation": '
         '{"text": "Can I delete it?", "comment": "yes"}}\n]\n</assistant_citations>')
check(mind.clean_user_text(cites) == '(on "Can I delete it?") yes', "quote-reply comment kept")
check(mind.clean_user_text("<command-message>x</command-message>\n<command-name>x</command-name>\n"
                           "<skill-format>true</skill-format>", True) is None, "skill the assistant ran is not the user's")
check(mind.clean_user_text("<command-message>x</command-message>\n<command-name>/x</command-name>") ==
      "[ran skill/command /x]", "typed slash command kept")

# the assistant's actions reach the learner (reads left out), so corrections and workflows make sense
acts_t = SBX + "/acts.jsonl"
with open(acts_t, "w") as f:
    for o in ({"type": "user", "message": {"role": "user", "content": "ship it"}},
              {"type": "assistant", "message": {"role": "assistant", "content": [
                  {"type": "tool_use", "name": "Read", "input": {"file_path": "/x/a.ts"}},
                  {"type": "tool_use", "name": "Bash", "input": {"command": "git status"}},
                  {"type": "tool_use", "name": "Bash", "input": {"command": "git push --force origin main"}},
                  {"type": "tool_use", "name": "mcp__github__create_pull_request", "input": {"title": "fix: example"}},
                  {"type": "text", "text": "Pushed."}]}},
              {"type": "user", "message": {"role": "user", "content": "never force-push main"}}):
        f.write(json.dumps(o) + "\n")
es, _, _ = mind.parse_claude(acts_t, 0)
pairs = mind.new_pairs(es, [])
dg = mind.render_session(1, {"provider": "claude", "session_id": "a", "transcript_path": acts_t}, "", pairs)
check('"ai_did": ["Bash: git push --force origin main", "mcp:github.create_pull_request: fix: example"]' in dg
      and "a.ts" not in dg and "git status" not in dg, "assistant actions in digest, reads left out")
code = 'await Promise.allSettled(["ls -la; git push origin x", "cat a"]); tools.delegate_task({})\n*** Update File: src/a.ts'
check(mind.codex_exec_actions(code) == ["shell: git push origin x", "edit: src/a.ts", "delegate_task"], "Codex exec actions parsed")

# Antigravity: typed text sits in <USER_REQUEST>; tool args are JSON-encoded strings
agt = SBX + "/gemini/antigravity/brain/conv-1/.system_generated/logs/transcript.jsonl"
os.makedirs(os.path.dirname(agt), exist_ok=True)
with open(agt, "w") as f:
    for o in ({"source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "You are an agent"},
              {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-03T10:00:00Z",
               "content": "<USER_REQUEST>\nAlways use pnpm here.\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\ntime\n</ADDITIONAL_METADATA>"},
              {"source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                  {"name": "view_file", "args": {"AbsolutePath": json.dumps("/x/a.ts")}},
                  {"name": "run_command", "args": {"CommandLine": json.dumps("pnpm install"), "Cwd": json.dumps("/x")}}]},
              {"source": "MODEL", "type": "GENERIC", "content": "tool output"},
              {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Installed with pnpm."}):
        f.write(json.dumps(o) + "\n")
es, _, _ = mind.parse_antigravity(agt, 0)
check([(e["role"], e["text"]) for e in es] == [("user", "Always use pnpm here."), ("act", "run_command: pnpm install"),
                                               ("ai", "Installed with pnpm.")],
      "Antigravity: user request, actions and reply parsed: %s" % [(e["role"], e["text"]) for e in es])
check(mind.antigravity_transcript("conv-1") == agt, "Antigravity transcript found from the conversation id")
before = set(os.listdir(H + "/state/queue"))
r = subprocess.run([sys.executable, E, "hook", "stop", "--provider", "antigravity"], capture_output=True, text=True,
                   input=json.dumps({"conversationId": "conv-1", "transcriptPath": agt}), env=dict(env, CLAUDECODE="1"))
check(r.stdout.strip() == "{}" and set(os.listdir(H + "/state/queue")) == before,
      "Antigravity stop hook answers {} and skips agy started by another agent")

# ---- ingestion: only what the person typed reaches the learner ----
def jl(path, rows):
    with open(path, "w") as f:
        f.write("".join(json.dumps(r) + "\n" for r in rows))
    return path

U = lambda text, **kw: dict({"type": "user", "message": {"role": "user", "content": text}}, **kw)
A = lambda text: {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}
cl = jl(SBX + "/abc123.jsonl", [
    U("old parent message", sessionId="parent0"),                      # copied by a resume
    U("forked copy", sessionId="abc123", forkedFrom={"sessionId": "p"}),
    U("<artifact-content-authored-by-others/>\nThis session is being continued...", isCompactSummary=True,
      isVisibleInTranscriptOnly=True, sessionId="abc123"),
    U("(Re-invocation of /x — loaded)", isMeta=True, sourceToolUseID="toolu_1", sessionId="abc123"),
    U("Update on pull request #12 (https://x), which T3 Code is watching for you:\n- 1 new comment", sessionId="abc123"),
    U("You are in a side chat beside the main thread.\nUse t3_thread_read.\n\nUser message:\nwhat does this do?",
      sessionId="abc123"),
    U('<t3_context version="1">image metadata</t3_context>\nwhy so big?', sessionId="abc123"),
    U("<command-message>sample-skill</command-message>\n<command-name>/sample-skill</command-name>\n"
      "<command-args>this style pls</command-args>", sessionId="abc123"),
    U("don't push yet, explain /sample-skill this style pls", isMeta=True, sessionId="abc123"),
    A("ok"),
    U("same again", sessionId="abc123", timestamp="t1"), A("did it"), U("same again", sessionId="abc123", timestamp="t2"),
])
es, _, _ = mind.parse_claude(cl, 0)
users = [e["text"] for e in es if e["role"] == "user"]
check(users == ["what does this do?", "why so big?",
                "[ran skill/command /sample-skill] don't push yet, explain /sample-skill this style pls",
                "same again", "same again"], "Claude: copies, summaries, harness text skipped; side chat and skill args kept once: %s" % users)
p1 = mind.new_pairs(es, [])
check(len(p1) == 5 and len(mind.new_pairs(es, [p[0] for p in p1[:4]])) == 1, "a repeated message counts again")

cx = jl(SBX + "/codex.jsonl", [
    {"type": "session_meta", "payload": {"source": "cli"}},
    {"type": "response_item", "payload": {"type": "function_call", "name": "request_user_input_async",
     "arguments": json.dumps({"questions": [{"title": "Push or keep local?", "options": ["Keep local", "Push"]}]})}},
    {"type": "response_item", "payload": {"type": "message", "role": "user",
     "content": [{"type": "input_text", "text": "Push or keep local?\nKeep local"}]}},
])
es, _, _ = mind.parse_codex(cx, 0)
check([(e["role"], e["text"]) for e in es] == [("ai", "Push or keep local?"), ("user", "Keep local")],
      "Codex: the assistant's question is not the person's words")

gdir = SBX + "/grok/sessions/x/g1"
os.makedirs(gdir, exist_ok=True)
json.dump({"session_kind": "headless"}, open(gdir + "/summary.json", "w"))
gh = jl(gdir + "/chat_history.jsonl", [{"type": "user", "content": "<user_query>Reply with exactly x</user_query>"}])
check(mind.parse_grok(gh, 0)[2] == "headless session", "Grok headless runs skipped")
before = set(os.listdir(H + "/state/queue"))
subprocess.run([sys.executable, E, "hook", "stop"], input=json.dumps({"session_id": "g1", "transcript_path": gh}),
               text=True, env=dict(env, GROK_HOOK_EVENT="stop", CLAUDECODE="1"))
check(set(os.listdir(H + "/state/queue")) == before, "Grok started by another agent is not queued")

# ---- redaction ----
row = mind.render_session(1, {"provider": "claude", "session_id": "r", "transcript_path": "x"}, "",
                          [("h", "", 'config: {"api_key": "abcdefgh12345678", "client_secret": "zzzzzzzz9999"}', [], 0)])
check("abcdefgh" not in row and "zzzzzzzz" not in row and all(json.loads(l) for l in row.splitlines()[1:]),
      "JSON secrets redacted before encoding, rows stay valid")
check(mind.redact("SECRET_KEY=abcd1234efgh5678") == "[REDACTED]" and "abcdefgh1234" not in mind.redact("api_key: abcdefgh1234")
      and mind.redact("DEMO_SECRET_KEY=op://vault/item/key") == "DEMO_SECRET_KEY=op://vault/item/key",
      "*_SECRET_KEY and YAML secrets redacted, op:// references kept")

# ---- skills: vendored packs are not tuned; a path marker, not text, excludes ----
sk2 = SBX + "/skills2"
for name, extra in (("vendored", "LICENSE.txt"), ("mine", None)):
    os.makedirs(sk2 + "/" + name, exist_ok=True)
    open(sk2 + "/%s/SKILL.md" % name, "w").write("---\nname: %s\ndescription: d\n---\nuses gstack helpers\n" % name)
    if extra:
        open(sk2 + "/%s/%s" % (name, extra), "w").write("MIT")
names = [s_["name"] for s_ in mind.editable_skills({"skill_roots": [sk2], "skill_exclude_markers": ["gstack"]})]
check(names == ["mine"], "vendored skills excluded, own skill that mentions gstack kept: %s" % names)
eligible = mind.editable_skills({"skill_roots": [str(skill_paths[0].parent)]})
check(all(s["name"] != "tune-brain" for s in eligible), "the learner leaves the bundled skill under installer control")

# ---- evidence retention: a quarter of finished digests, bulky files trimmed, few failed runs ----
mind.RUNS = Path(SBX) / "prune-fixture"
from datetime import datetime as _dt, timedelta as _td
for i in range(40):
    d = mind.RUNS / ((_dt.now() - _td(hours=i)).strftime("%Y%m%d-%H%M%S-") + "%06d" % i)
    d.mkdir(parents=True)
    for n in ("digest.md", "summary.json", "codex.log"):
        (d / n).write_text("{}")
old = mind.RUNS / ((_dt.now() - _td(days=100)).strftime("%Y%m%d-%H%M%S-000000"))
old.mkdir()
(old / "summary.json").write_text("{}")
for i in range(8):
    (mind.RUNS / ("29990101-0000%02d-000000" % i)).mkdir()  # unfinished
mind.prune_runs()
left = sorted(p.name for p in mind.RUNS.iterdir())
done = [p for p in mind.RUNS.iterdir() if (p / "summary.json").exists()]
check(old.name not in left and len(done) == 40 and len(left) == 45, "old digests expire, recent ones stay, 5 failed kept")
check(sum((p / "codex.log").exists() for p in done) == 30 and all((p / "digest.md").exists() for p in done),
      "bulky files trimmed after the newest 30, digests kept")
check("older digests" in mind.recent_evidence() and mind.recent_evidence().count("\n") < 60, "evidence list stays short")

# ---- self-check: re-add a dropped hook and re-trust Codex, only our exact commands ----
cursor_hooks = SBX + "/cursor/hooks.json"
data = json.load(open(cursor_hooks))
data["hooks"]["stop"] = []
json.dump(data, open(cursor_hooks, "w"))
json.dump({"at": 0}, open(H + "/state/selfcheck.json", "w"))
sc = lambda **kw: subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); import mind; mind.selfcheck()"
                                  % (H + "/engine")], env=dict(env, **kw), capture_output=True, text=True)
sc(FAKE_TRUST="untrusted")
trusted = json.load(open(H + "/fake_trusted")) if os.path.exists(H + "/fake_trusted") else []
check(any("mind.py" in h["command"] for h in json.load(open(cursor_hooks))["hooks"]["stop"]), "self-check re-added Cursor hook")
check(sorted(trusted) == ["k:post_tool_use:0:0", "k:session_start:0:0", "k:session_start:1:0", "k:stop:0:0"],
      "self-check trusted only our exact Codex hooks: %s" % trusted)
check("self-check repaired" in open(H + "/state/mind.log").read(), "self-check logged the repair")
json.dump({"at": 0}, open(H + "/state/selfcheck.json", "w"))
sc(FAKE_TRUST="never")
check("could not repair its hooks" in open(H + "/state/context.md").read(), "unrepairable hooks surface in context")
json.dump({"at": 0}, open(H + "/state/selfcheck.json", "w"))
sc(FAKE_TRUST="trusted")
check("could not repair its hooks" not in open(H + "/state/context.md").read(), "setup notice cleared once fixed")

# ---- pipeline: broken learner checkout and a stale git lock don't stop learning ----
open(H + "/state/work/.git", "w").write("gitdir: /nonexistent\n")
lock = B + "/.git/index.lock"
open(lock, "w").close()
os.utime(lock, (time.time() - 3600, time.time() - 3600))
add_msg("from now on note this")
learn("note", session="s7", FAKE_NOTE="after-repair")
check("after-repair" in open(B + "/topics/notes.md").read() if os.path.exists(B + "/topics/notes.md") else False,
      "broken checkout rebuilt and stale lock cleared; the note landed")
skills_md = sorted(d for d in os.listdir(H + "/state/runs"))[-1]
check("no skill signal" in open(H + "/state/runs/%s/skills.md" % skills_md).read(), "skills list only sent when relevant")

# index.md can't grow past the context limit, and the Map survives a long hand-edited index
cfg["max_digest_chars"] = 60000
json.dump(cfg, open(H + "/config.json", "w"))
add_msg("from now on keep a topic for this")
idx_before = open(B + "/index.md").read()
learn("bloat", session="s6")
check("filler preference" not in open(B + "/index.md").read() and os.path.exists(B + "/topics/new.md"),
      "oversized index edit discarded, other files kept")
open(B + "/index.md", "w").write("# Brain\n\n## How I work\n" + "".join("- pref %d\n" % i for i in range(2000))
                                 + "\n## Map\n- topics/new.md: the new topic\n")
r = run(sys.executable, E, "render")
ctx = open(H + "/state/context.md").read()
check("- topics/new.md: the new topic" in ctx and "- pref 0" in ctx and len(ctx) <= 9500, "render keeps the Map when cutting")
open(B + "/index.md", "w").write(idx_before)
subprocess.run(["git", "-C", B, "commit", "-qam", "restore"], env=env)

# ---- every reply: the reply rules are sent again next to each prompt (Claude) ----
r = run(sys.executable, E, "hook", "prompt", input="{}")
check(r.stdout.strip() == "", "the prompt hook is silent when the index has no Every reply section")
kept = open(B + "/index.md").read()
open(B + "/index.md", "w").write(kept.replace("## How I work", "## Every reply\n- Lead with the answer.\n\n## How I work", 1))
out = json.loads(run(sys.executable, E, "hook", "prompt", input="{}").stdout)["hookSpecificOutput"]
check(out["hookEventName"] == "UserPromptSubmit" and out["additionalContext"].endswith("- Lead with the answer.")
      and "How I work" not in out["additionalContext"], "the prompt hook repeats only the Every reply rules")
check(run(sys.executable, E, "hook", "prompt", input="{}", extra={"MIND_LEARNER": "1"}).stdout == "", "the prompt hook stays silent inside the learner")
open(B + "/index.md", "w").write(kept)

# ---- repeats: a rule the person had to ask for again is counted and reaches the learner at the limit ----
check(mind.clean_user_text('[T3 Code: the agent in T3 thread "x" sent this message, not the user.] Prefer tabs.') is None,
      "a message written by another agent is not the person's")
rule = "Prefer short answers that lead with the result"
open(B + "/index.md", "a").write("- %s.\n" % rule)
subprocess.run(["git", "-C", B, "commit", "-qam", "add rule"], env=env)
for i in range(3):
    add_msg("too long again, shorter please %d" % i)
    learn("repeat", session="s8", FAKE_RULE="- " + rule)
misses = list(json.load(open(H + "/state/misses.json")).values())
check([m["count"] for m in misses] == [3] and misses[0]["rule"] == rule, "repeats counted once per run; a paraphrase is ignored: %s" % misses)
add_msg("one more message")
learn("none", session="s8")
prompt = open(H + "/state/runs/%s/prompt.md" % sorted(os.listdir(H + "/state/runs"))[-1]).read()
check(rule in prompt.split("Rules missed")[1].split("## Skill suggestions")[0], "a rule missed 3 times is sent to the learner to fix")
status_out = run(sys.executable, E, "status").stdout
check(rule in status_out, "status shows the rules the person had to repeat")
add_msg("here is a long answer", role="assistant")
add_msg("too long again, shorter please, and one more")
learn("repeat", session="s8", FAKE_RULE="- " + rule, FAKE_MESSAGE="a message that is not in this batch")
check(json.load(open(H + "/state/misses.json")).popitem()[1]["count"] == 3, "a repeat whose message is not in the batch is not counted")
replies = [json.loads(line) for line in open(H + "/state/replies.jsonl")]
check(replies and replies[-1]["chars"] == len("here is a long answer") and replies[-1]["provider"] == "claude",
      "each answered reply is logged with its length: %s" % replies[-1:])
report = mind.outcome_report()
check("By assistant: claude" in report and "Reply length in characters" in report, "the outcome report shows the miss rate: %s" % report)
check("measured results, last 14 days" in run(sys.executable, E, "status").stdout, "status prints the measured results")
open(B + "/index.md", "w").write(open(B + "/index.md").read().replace(rule, "When a reply is longer than a screen: lead with the result"))
subprocess.run(["git", "-C", B, "commit", "-qam", "rewrite rule"], env=env)
check(mind.live_misses() == {}, "a rewritten rule starts a fresh count")
history = mind.miss_history_report()
check(history.count("rule rewritten since") == 3 and "I had to ask again" in history, "misses stay in the history after a rewrite: %s" % history)
os.makedirs(SBX + "/codex/sessions", exist_ok=True)
open(SBX + "/codex/sessions/a.jsonl", "w").write('{"cmd": "cat %s/topics/notes.md"}' % B)
check("Codex, 1 sessions. Opened: topics/notes.md 1." in mind.note_use_report(), "the note-use report counts opened notes: %s" % mind.note_use_report())

# ---- weekly cleanup: starts a week after install, lands like a learner change, can't wipe the brain ----
check(json.load(open(H + "/state/cleanup.json"))["at"] > 0 and "cleanup run" not in open(H + "/state/mind.log").read(),
      "a new brain starts the cleanup clock instead of cleaning")
size = lambda: sum(len(p.read_text()) for p in Path(B).rglob("*.md"))
before, head = size(), git("rev-parse", "HEAD")
run(sys.executable, E, "cleanup", extra={"FAKE_MODE": "wipe"})
check(git("rev-parse", "HEAD") == head and size() == before and status() == "", "a cleanup that removes most of the brain is discarded")
json.dump({"at": 1}, open(H + "/state/cleanup.json", "w"))
add_msg("from now on keep this tidy")
learn("note", session="s9", FAKE_NOTE="tidy")
check(open(B + "/topics/notes.md").read().count("note tidy") == 2 and "cleanup committed" in open(H + "/state/mind.log").read()
      and json.load(open(H + "/state/cleanup.json"))["at"] > 1, "a due cleanup runs after the queue is empty and lands in the brain")
r = run(sys.executable, E, "undo")
check("Reverted" in r.stdout and open(B + "/topics/notes.md").read().count("note tidy") == 1, "undo reverts the cleanup")

# Another tool can replace a provider skill between setup and uninstall.
foreign_skill = skill_paths[-1]
foreign_skill.unlink()
foreign_skill.mkdir()
(foreign_skill / "SKILL.md").write_text("user-owned skill")
conflict = run(sys.executable, SRC + "/mind.py", "install", "--no-trust")
check(conflict.returncode != 0 and str(foreign_skill) in conflict.stderr,
      "an unrelated skill with the same name prevents installation")
r = run(sys.executable, SRC + "/mind.py", "uninstall")
check(r.returncode == 0 and all(not os.path.lexists(path) for path in skill_paths[:-1])
      and (foreign_skill / "SKILL.md").read_text() == "user-owned skill" and canonical_skill.exists(),
      "uninstall removes exactly the owned provider links")
claude = json.load(open(SBX + "/claude.json"))
check(claude == {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "/usr/bin/other"}]}]}},
      "uninstall removed only our hooks")
check(json.load(open(SBX + "/gemini/config/hooks.json")) == {"other": {"Stop": [{"command": "/usr/bin/other"}]}}
      and not os.path.exists(SBX + "/gemini/config/rules/personal-brain.md"),
      "uninstall removed only our Antigravity hook and rule")
print("\n%d failure(s)" % len(fails))
sys.exit(1 if fails else 0)
