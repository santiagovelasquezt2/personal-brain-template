#!/usr/bin/python3
"""Personal lint covers TypeScript, JavaScript, React, HTML, CSS and Python, and each file type gets the
repository's own linter for it, found from the nearest config (monorepos keep configs in packages)."""
import json
import os
import shutil
import sys

from harness import Sandbox

sb = Sandbox("lintlang")
check = sb.check
real_sg = shutil.which("ast-grep", path=os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin")
if not real_sg:
    sb.skip("ast-grep is not installed (brew install ast-grep): language support not exercised")
    sys.exit(sb.done())

order_log = sb.root / "order.log"
sb.env["ORDER_LOG"] = str(order_log)
bin_dir = sb.root / "bin"
# stand-ins for the team's linters: log the folder they ran in and their arguments, fail on a "LINT-ME" line
FAKE = ('#!/bin/sh\necho "%s $(basename "$PWD") $*" >> "$ORDER_LOG"\nbad=0\nfor f in "$@"; do case "$f" in -*|check) ;; '
        '*) if grep -n "LINT-ME" "$f"; then bad=1; fi;; esac; done\nexit $bad\n')


def fake(path, name):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FAKE % name)
    path.chmod(0o755)


for name in ("ruff", "stylelint", "htmlhint"):
    fake(bin_dir / name, name)
(bin_dir / "sg-logged").write_text('#!/bin/sh\necho "ast-grep $1" >> "$ORDER_LOG"\nexec %s "$@"\n' % real_sg)
(bin_dir / "sg-logged").chmod(0o755)
sb.install()
sb.config(ast_grep_bin=str(bin_dir / "sg-logged"))
lint_dir = sb.home / "lint"
check("languageGlobs" in (lint_dir / "sgconfig.yml").read_text(), "the library parses every JS and TS file the same way")

# a web monorepo: ESLint configured in one package (binary hoisted to the root), the rest at the root
repo = sb.repo("web")
site = repo / "apps" / "site"
files = {
    "package.json": json.dumps({"name": "web", "private": True, "stylelint": {"rules": {}}}),
    ".gitignore": "node_modules/\n",
    ".htmlhintrc": "{}\n",
    "pyproject.toml": "[tool.ruff]\nline-length = 100\n",
    "apps/site/eslint.config.js": "export default [];\n",
    "apps/site/src/old.ts": "export const n: number = 1;\nconsole.log(n);\n",
    "apps/site/src/old.js": "console.log('legacy');\n",
}
for rel, text in files.items():
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text)
fake(repo / "node_modules" / ".bin" / "eslint", "eslint")
sb.git(repo, "add", "-A")
sb.git(repo, "commit", "-qm", "web app")


def propose(data):
    path = sb.root / ("proposal-%s.json" % data["id"])
    path.write_text(json.dumps(dict(data, seen=["web, chat 1", "web, chat 2"], why="a repeated review comment")))
    return sb.mind("lint", "propose", path, "--in", repo)


RULES = [
    {"id": "no-console", "language": "typescript", "rule": {"pattern": "console.log($$$ARGS)"},
     "message": "Use the logger", "bad": "console.log(x)\n", "good": "logger.info(x)\n"},
    {"id": "async-effect", "language": "react", "rule": {"pattern": "useEffect(async () => $BODY, $$$REST)"},
     "message": "An effect callback cannot be async", "bad": "useEffect(async () => { await load() }, [])\n",
     "good": "useEffect(() => { load() }, [])\n"},
    {"id": "jsx-img-alt", "language": "tsx", "rule": {"pattern": "<img $$$ATTRS />", "not": {"has": {
        "kind": "jsx_attribute", "has": {"kind": "property_identifier", "regex": "^alt$"}}}},
     "message": "Images need alt text", "bad": 'const i = <img src="a.png" />\n', "good": 'const i = <img src="a.png" alt="A" />\n'},
    {"id": "img-alt", "language": "html", "rule": {"kind": "element", "has": {"kind": "start_tag", "all": [
        {"has": {"kind": "tag_name", "regex": "^img$"}},
        {"not": {"has": {"kind": "attribute", "has": {"kind": "attribute_name", "regex": "^alt$"}}}}]}},
     "message": "Images need alt text", "bad": '<img src="a.png">\n', "good": '<img src="a.png" alt="A">\n'},
    {"id": "no-important", "language": "css", "rule": {"kind": "important"},
     "message": "Avoid !important", "bad": "a { color: red !important; }\n", "good": "a { color: red; }\n"},
    {"id": "no-print", "language": "py", "rule": {"pattern": "print($$$ARGS)"},
     "message": "Use the logger", "bad": 'print("hi")\n', "good": 'log.info("hi")\n'},
]
outs = {r["id"]: propose(r) for r in RULES}
check(all(o.returncode == 0 for o in outs.values()), "a rule for each language is accepted: %s"
      % {k: o.stderr.strip()[-200:] for k, o in outs.items() if o.returncode})
check("(JavaScript/TypeScript/React, warning)" in outs["no-console"].stdout
      and "Existing code it would flag: 2 in" in outs["no-console"].stdout,
      "a TypeScript rule also counts the .js file it would flag: %s" % outs["no-console"].stdout[:300])
stored = {r["id"]: (lint_dir / "proposals" / (r["id"] + ".yml")).read_text() for r in RULES}
check(all('language: "tsx"' in stored[k] for k in ("no-console", "async-effect", "jsx-img-alt"))
      and 'language: "python"' in stored["no-print"], "language names are stored the way ast-grep reads them")
for r in RULES:
    sb.mind("lint", "approve", r["id"])
check(len(list((lint_dir / "rules").glob("*.yml"))) == len(RULES), "every rule is approved")

seeded = {
    "apps/site/src/api.ts": "export function get(): void {\n  console.log('fetching');\n}\n",
    "apps/site/src/Button.tsx": ("import { useEffect } from 'react';\nexport function Button() {\n"
                                 "  useEffect(async () => { await load(); }, []);\n  console.log('render');\n"
                                 "  return <img src=\"b.png\" />;\n}\n"),
    "apps/site/src/Legacy.jsx": "export const Legacy = () => {\n  useEffect(async () => { await go(); }, []);\n  return <div />;\n};\n",
    "apps/site/src/util.mjs": "export const log = (x) => console.log(x);\n",
    "public/index.html": '<!doctype html>\n<html><body>\n<img src="logo.png">\n<img src="ok.png" alt="ok">\n</body></html>\n',
    "styles/site.css": ".button { color: red !important; }\n.ok { color: blue; }\n",
    "scripts/tool.py": 'import sys\nprint("debug", sys.argv)\n',
}
for rel, text in seeded.items():
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text)
order_log.unlink(missing_ok=True)
r = sb.mind("lint", "check", *[repo / rel for rel in seeded])
out = r.stdout
expected = ["api.ts:2 [no-console]", "Button.tsx:3 [async-effect]", "Button.tsx:4 [no-console]", "Button.tsx:5 [jsx-img-alt]",
            "Legacy.jsx:2 [async-effect]", "util.mjs:1 [no-console]", "index.html:3 [img-alt]", "site.css:1 [no-important]",
            "tool.py:2 [no-print]"]
missing = [e for e in expected if e not in out]
check(r.returncode == 1 and not missing, "a seeded violation in each language is caught; missing: %s" % missing)
check("index.html:4" not in out and "site.css:2" not in out, "clean lines are not flagged")
runs = order_log.read_text().splitlines()
check(runs[-1] == "ast-grep scan" and len(runs) == 5, "every team linter ran before the personal rules: %s" % runs)
check("eslint site src/Button.tsx src/Legacy.jsx src/api.ts src/util.mjs" in runs,
      "ESLint ran from the package that configures it, on its JS and TS files, using the root's hoisted binary: %s" % runs)
check("stylelint web --allow-empty-input styles/site.css" in runs and "htmlhint web public/index.html" in runs
      and "ruff web check --quiet scripts/tool.py" in runs, "stylelint, HTMLHint and ruff each got their own files: %s" % runs)
check("repository linter (eslint in apps/site): passed" in out, "the report names the package a linter ran in")

# the team's linter failing on a CSS file is reported first, then the personal rules
(repo / "styles" / "site.css").write_text(".button { color: red !important; } /* LINT-ME */\n")
out = sb.mind("lint", "check", repo / "styles" / "site.css").stdout
check(out.index("1. repository linter (stylelint): FAILED") < out.index("2. personal rules: FAILED"),
      "a CSS file gets stylelint, then the personal rules: %s" % out)

# an edit to one React file runs only the linters for that file
order_log.unlink(missing_ok=True)
payload = {"session_id": "e1", "cwd": str(repo), "hook_event_name": "PostToolUse", "tool_name": "Write",
           "tool_input": {"file_path": str(repo / "apps/site/src/Button.tsx")}}
res = sb.hook("tool", payload)[0] or {}
check(res.get("decision") == "block" and "[async-effect]" in res.get("reason", ""), "a React edit is checked after the edit")
check(order_log.read_text().splitlines() == ["eslint site src/Button.tsx", "ast-grep scan"],
      "only ESLint and the personal rules ran: %s" % order_log.read_text())

# a hand-written rule under the old language names would never run, so `lint test` says so
(lint_dir / "rules" / "by-hand.yml").write_text((lint_dir / "rules" / "no-console.yml").read_text()
                                                .replace('id: "no-console"', 'id: "by-hand"').replace('"tsx"', '"typescript"'))
r = sb.mind("lint", "test")
check(r.returncode == 1 and "by-hand: language must be tsx, not typescript" in r.stdout, "lint test flags a rule that cannot run")
os.unlink(lint_dir / "rules" / "by-hand.yml")
check(sb.mind("lint", "test").returncode == 0, "every rule flags its bad example and passes its good one")
sys.exit(sb.done())
