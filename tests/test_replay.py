#!/usr/bin/python3
"""Replay past misses before rules change: a worse rewrite is rejected, a better one lands."""
import json
import sys

from harness import Sandbox, transcript_rows

sb = Sandbox("replay")
sb.install()
check = sb.check
RULE = "Prefer short answers that lead with the result"
idx = (sb.brain / "index.md").read_text().replace("## How I work\n", "## How I work\n\n- %s.\n" % RULE)
sb.write_note("index.md", idx)
LONG = "Here is the full background. " + "Every detail of the setup, explained step by step. " * 30
t = sb.root / "chat.jsonl"
cases_file = sb.home / "state" / "replay_cases.json"


def index():
    return (sb.brain / "index.md").read_text()


# two chats where a long reply was pushed back on and the short one after it was accepted
for n, chat in enumerate(("s1", "s2")):
    path = sb.root / ("chat-%s.jsonl" % chat)
    transcript_rows(path, [("user", "explain the deploy setup %d" % n), ("ai", LONG), ("user", "too long again, shorter please (chat %d)" % n),
                           ("ai", "Deploys run from main. Merge, then watch CI."), ("user", "thanks, that works")])
    sb.learn("repeat", path, chat, FAKE_RULE="- " + RULE, FAKE_MESSAGE="too long again, shorter please")
cases = list(json.loads(cases_file.read_text()).values())
check(len(cases) == 2 and all(c["asked"].startswith("explain the deploy setup") and c["rejected"].startswith("Here is the full")
                              and c["accepted"] == "Deploys run from main. Merge, then watch CI." for c in cases),
      "each miss is saved as a case: the request, the rejected reply and the accepted reply")
check("2 ready, 0 waiting" in sb.mind("status").stdout, "status counts the saved cases")


def rewrite(new_text, session, extra=None, **env):
    path = sb.root / ("chat-%s.jsonl" % session)
    transcript_rows(path, [("user", "from now on keep this in mind %s" % session)])
    sb.learn("rewrite", path, session, FAKE_FIND=RULE, FAKE_REPLACE=new_text, **dict(env, **({"FAKE_EXTRA": extra} if extra else {})))
    return json.loads((sb.latest_run() / "summary.json").read_text())


# a deliberately worse rewrite: the rules now point at the long replies the person pushed back on
before = index()
summary = rewrite("Give detailed answers with the full background", "w1", extra="an unrelated new note")
check(index() == before, "a worse rewrite of index.md is rejected")
check(any("kept the old index.md" in g and "old rules picked the accepted reply 2 time(s)" in g and "new rules 0" in g
          for g in summary["guard"]), "the run records both scores: %s" % summary["guard"])
check((sb.brain / "topics" / "extra.md").exists(), "the run's other edits still land")
check("replay reject" in sb.log(), "the rejection is logged")

# a better rewrite (here: one that describes the accepted replies at least as well) passes
summary = rewrite("When a reply runs past one screen, keep it short and put the result first", "w2")
check("keep it short and put the result first" in index() and RULE not in index(), "a rewrite that scores no worse lands")
check(any("replay: replayed 2 saved miss(es)" in g and "(cached)" in g for g in summary["guard"]),
      "the old rules' score comes from the cache when they were scored before: %s" % summary["guard"])
RULE = "When a reply runs past one screen, keep it short and put the result first"

# a hand edit that made things worse is repaired by a rewrite that scores higher
sb.write_note("index.md", index().replace(RULE, "Give detailed answers with the full background"))
RULE = "Give detailed answers with the full background"
summary = rewrite("Keep answers short: the result first, details only when asked", "w3")
check("Keep answers short" in index() and any("old rules picked the accepted reply 0 time(s)" in g and "new rules 2" in g
                                              for g in summary["guard"]), "a strictly better rewrite passes")
RULE = "Keep answers short: the result first, details only when asked"

# no replay, no rule change
before = index()
summary = rewrite("Give detailed answers", "w4", FAKE_JUDGE="fail")
check(index() == before and any("could not replay" in g for g in summary["guard"]), "if the judge fails, the old rules stay")

# a note change with no saved case for it is not replayed
calls = (sb.home / "judge_calls").read_text().count("call")
transcript_rows(sb.root / "chat-n1.jsonl", [("user", "from now on note this")])
sb.learn("note", sb.root / "chat-n1.jsonl", "n1", FAKE_NOTE="plain")
check((sb.home / "judge_calls").read_text().count("call") == calls and "note plain" in (sb.brain / "topics" / "notes.md").read_text(),
      "edits that touch no missed rule land without a replay")

# the weekly cleanup is gated the same way
before = index()
sb.mind("cleanup", FAKE_MODE="rewrite", FAKE_FIND=RULE, FAKE_REPLACE="Give detailed answers")
summary = json.loads((sb.latest_run() / "summary.json").read_text())
check(index() == before and any("discarded the cleanup" in g and "new rules 0" in g for g in summary["guard"]),
      "a cleanup that makes the rules worse is discarded")
sb.mind("cleanup", FAKE_MODE="wipe")
check(index() == before, "a wipe is still discarded while fewer than 5 misses are saved")
sb.mind("cleanup", FAKE_MODE="rewrite", FAKE_FIND=RULE, FAKE_REPLACE="Short answers first; details on request")
check("Short answers first" in index(), "a cleanup that scores no worse lands")

# the old guards are gone from the prompts
learner = (sb.home / "engine" / "learner_prompt.md").read_text()
cleanup = (sb.home / "engine" / "cleanup_prompt.md").read_text()
check("fewer than about 30 replies" not in learner and "about 30 or more replies since" not in cleanup
      and "replays those cases" in learner and "replays those cases" in cleanup,
      "the prompts describe the replay instead of waiting for 30 replies")
sys.exit(sb.done())
