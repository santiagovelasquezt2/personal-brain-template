"""Replay past misses before a rule change lands.

Each miss is saved as a case: what the person asked, the reply they pushed back on, and the reply they accepted next.
Before the learner or the weekly cleanup commits a change to `index.md` or to a note that holds a missed rule, a judge
model reads the old rules and the new rules and, for each case, picks the reply those rules point to. The score is how
many accepted replies the rules pick. A change that scores lower than the rules it replaces does not land. The judge's
score moves by 1 or 2 between two runs on the same rules, so a small drop is replayed a second time before it counts.
"""
import json
from pathlib import Path

import mind

CASES = mind.STATE / "replay_cases.json"
CACHE = mind.STATE / "replay_cache.json"
PROMPT = "replay_prompt.md"
SCHEMA = "replay_output.schema.json"
MAX_CASES = 20        # the newest ready cases are replayed
MIN_CASES = 5         # below this, the weekly cleanup also keeps its old size floor
REPLY_CHARS = 1500    # each reply as the judge sees it; its full length is given beside it
RECHECK = 2           # a drop this small can be the judge's own run-to-run change: replay both sides once more
                      # (twice this when the old score was a saved one, which can also be a lucky one)


def load():
    return mind.read_json(CASES, {})


def add_case(path, rule, msg, evidence=""):
    cases = load()
    cid = mind.sha("%s\0%s\0%s" % (msg["msg"], path, mind._norm(rule)))
    if cid not in cases:
        case = {"id": cid, "at": mind.now_iso(), "path": path, "rule": rule, "chat": msg["chat"],
                "provider": msg["provider"], "msg": msg["msg"], "asked": msg.get("asked", ""),
                "feedback": mind.clip(msg["user"], 800), "evidence": evidence,
                "rejected": msg.get("ai", ""), "rejected_chars": msg["chars"], "accepted": None}
        if msg.get("model"):
            case["model"] = msg["model"]
        cases[cid] = case
        mind.write_json_atomic(CASES, cases)


def complete_cases(msgs, missed):
    """A case is ready once the person's next message in that chat is not another miss: the reply just before it
    is the one they accepted."""
    cases, changed = load(), False
    order = {m["msg"]: i for i, m in enumerate(msgs)}
    for c in cases.values():
        if c.get("accepted") is not None:
            continue
        for m in msgs[order.get(c["msg"], -1) + 1:]:
            if m["chat"] != c["chat"] or m["msg"] == c["msg"] or m["msg"] in missed:
                continue
            if m.get("ai"):
                c.update(accepted=m["ai"], accepted_chars=m["chars"], completed=mind.now_iso())
                changed = True
            break
    if len(cases) > 300:  # keep the newest
        cases = dict(sorted(cases.items(), key=lambda kv: kv[1]["at"])[-300:])
        changed = True
    if changed:
        mind.write_json_atomic(CASES, cases)


def _split_ready(cases):
    """(active ready cases, count skipped because their model is no longer active for that provider)."""
    active = mind.active_models()
    kept, retired = [], 0
    for c in cases:
        if not (c.get("accepted") and c.get("rejected")):
            continue
        m, p = c.get("model"), c.get("provider")
        if m and p in active and m not in active[p]:
            retired += 1
            continue
        kept.append(c)
    return sorted(kept, key=lambda c: c["at"]), retired


def ready_cases():
    kept, _ = _split_ready(load().values())
    return kept[-MAX_CASES:]


def status_line():
    cases = list(load().values())
    kept, retired = _split_ready(cases)
    waiting = sum(c.get("accepted") is None and bool(c.get("rejected")) for c in cases)
    extra = " (%d from retired models skipped)" % retired if retired else ""
    return "%d ready%s, %d waiting for the reply the person accepted" % (len(kept), extra, waiting)


def accepted_slot(case):
    """Where the accepted reply sits (A or B). Fixed per case, so old and new rules see the same order."""
    return "A" if int(case["id"][:2], 16) % 2 == 0 else "B"


def rules_text(files, read):
    return "\n\n".join("### %s\n%s" % (f, read(f).strip() or "(empty)") for f in files)


def score(cfg, run_dir, rules, cases, tag, fresh=False):
    """How many cases the judge resolves to the accepted reply under these rules. Cached by rules and cases;
    `fresh` asks the judge again and replaces the saved score."""
    key = mind.sha(rules + "\0" + ",".join(c["id"] for c in cases))
    cache = mind.read_json(CACHE, {})
    if key in cache and not fresh:
        return cache[key]["score"], True
    items = []
    for c in cases:
        acc = (mind.clip(c["accepted"], REPLY_CHARS), c.get("accepted_chars"))
        rej = (mind.clip(c["rejected"], REPLY_CHARS), c.get("rejected_chars"))
        a, b = (acc, rej) if accepted_slot(c) == "A" else (rej, acc)
        items.append({"case": c["id"], "request": c.get("asked") or "(not saved)",
                      "reply_A": a[0], "reply_A_chars": a[1], "reply_B": b[0], "reply_B_chars": b[1]})
    prompt = (mind.ENGINE / PROMPT).read_text().replace("{{RULES}}", rules).replace(
        "{{CASES}}", json.dumps(items, indent=1, ensure_ascii=False))
    d = run_dir / ("replay-" + tag)
    d.mkdir(parents=True, exist_ok=True)
    (d / "prompt.md").write_text(prompt)
    judge = dict(cfg, model=cfg.get("replay_model") or cfg.get("model"), reasoning_effort=cfg.get("replay_effort") or "low")
    result = mind.run_codex(judge, prompt, d, mind.ENGINE / SCHEMA, d, "read-only")
    picks = {str(p.get("case")): p.get("pick") for p in result.get("picks") or [] if isinstance(p, dict)}
    value = sum(picks.get(c["id"]) == accepted_slot(c) for c in cases)
    cache[key] = {"score": value, "at": mind.now_iso()}
    if len(cache) > 200:
        cache = dict(sorted(cache.items(), key=lambda kv: kv[1]["at"])[-200:])
    mind.write_json_atomic(CACHE, cache)
    return value, False


def gate(cfg, run_dir, changed):
    """("skip" | "pass" | "reject", note, judged files). Only cases whose rule file changed are replayed; a change
    to index.md replays every case, since every chat reads it."""
    changed = set(changed)
    cases = [c for c in ready_cases() if "index.md" in changed or c["path"] in changed]
    if not cases:
        return "skip", "", []
    files = sorted({"index.md"} | {c["path"] for c in cases})
    old = rules_text(files, lambda f: mind.git("show", "HEAD:%s" % f, cwd=mind.WORK).stdout
                     if mind.git("cat-file", "-e", "HEAD:%s" % f, cwd=mind.WORK).returncode == 0 else "")
    new = rules_text(files, lambda f: mind.read_text(mind.WORK / f))
    judged = [f for f in files if f in changed]
    if old == new:
        return "skip", "", []
    try:
        before, cached = score(cfg, run_dir, old, cases, "old")
        after, _ = score(cfg, run_dir, new, cases, "new")
        note = ("replayed %d saved miss(es): the old rules picked the accepted reply %d time(s)%s, the new rules %d"
                % (len(cases), before, " (cached)" if cached else "", after))
        if after < before and before - after <= RECHECK * (2 if cached else 1):
            # One replay cannot tell a small drop from the judge's own noise, and a saved score can be a lucky one.
            before, _ = score(cfg, run_dir, old, cases, "old-2", fresh=True)
            after, _ = score(cfg, run_dir, new, cases, "new-2", fresh=True)
            note += "; replayed again: %d and %d" % (before, after)
    except Exception as e:  # the brain must never get worse unchecked: no replay, no rule change
        return "reject", "could not replay the saved misses (%s)" % mind.clip(str(e), 160), judged
    return ("reject" if after < before else "pass"), note, judged
