# Personal Brain for T3 Code

Give your assistants a shared memory on your Mac. The first install starts with an empty index. As you work, the learner saves preferences and pointers to project resources. Each project can use its own tools, accounts, and services.

## Set up your Mac

1. Accept the GitHub invitation while signed in to your personal account. On the repository page, choose **Code → Download ZIP** and expand the archive. To receive future updates with Git, clone the private repository instead. You can also choose **Use this template** to create a separate private repository under your own account.
2. Install [T3 Code for macOS](https://t3.codes/download). Open a local project and connect your chat provider. Choose Codex or Claude Code for the simplest first check. Cursor models, including Grok through Cursor, use a Cursor rule. The Grok CLI uses its own rule. Google Antigravity (the app, the IDE and the `agy` CLI) uses an always-on rule and a Stop hook in `~/.gemini/config/`. Other T3 provider adapters need a compatible hook or rule to use the brain.
3. Install Git and Python 3.9 or later. On a fresh Mac, run `xcode-select --install` in Terminal and let it finish. Check `git --version` and `python3 --version`. Install a recent [Codex CLI](https://github.com/openai/codex#quickstart) even if you normally chat with Claude or Grok. With Homebrew, use `brew install --cask codex`. Run `codex login` with your personal account, then check `codex login status`.
4. Open the downloaded repository folder as a local project in T3 Code. Ask the assistant: **“Run ./setup from this folder and verify Personal Brain is installed.”** You can also run `./setup` in Terminal from that folder. Run it as your normal Mac user.
5. Start a **new T3 chat** in any local project. Ask **“What is the title of the shared memory in your starting instructions? Answer without reading files.”** The answer should include **Personal Brain**. Existing chats can keep the instructions they received at startup.

You only install the engine once per Mac user. The installer configures the provider hooks and rules in your home folder, preserves other hook entries, and checks Codex hook trust. It does not install the optional chat providers.

You can start with one project. When you add another project in T3, tell the assistant where that project keeps its current documentation and which tools it uses. The learner can then put those pointers in a project note. Connect each service with your personal account when you need it.

## Tune Brain

In a T3 chat, say **“From now on, put user-visible changes first in release notes for this project.”** Tune Brain saves the rule locally and refreshes the shared context. Future chats apply it when they write release notes for this project. You can use plain language to add, correct, or remove a rule.

Codex, Claude Code, Cursor, the Grok CLI, and Antigravity use one installed skill. Each provider has a link to the same file. Start a new chat after installation to refresh the skill list. To add the skill to an existing installation, run `./setup` from the updated template.

## Check that it learns

The background learner can find useful patterns as you work. It waits for a quiet period (normally 45 seconds) and runs at most once every five minutes. Model processing takes additional time.

Run `python3 ~/.personal-brain/engine/mind.py status`. Check the last run, the rules you had to repeat, recent commits, and log. Open a fresh chat about that project to try the preference. A completed run may make no change when the request is temporary or the preference is already known. Projects grow their own notes as evidence accumulates.

## How it improves itself

A memory that only grows stops working: the index fills up, rules repeat, and nobody knows if a saved rule is applied. These parts of the engine handle this.

- **Repeats.** When you ask again for something a saved rule already covers ("shorter please" when the brain says to be brief), the learner records a miss for that rule. At 3 misses it must fix the rule: rewrite it as a clear "When X: do Y", or move it into the index that every chat loads. A rewritten rule starts a fresh count. `mind.py status` lists the rules you had to repeat. A miss counts once per message, and only when that message is in the batch the learner just read.
- **Measured results.** Each reply you answered is logged in `state/replies.jsonl` with its length and model (when recorded in the transcript). `status` reports the index size against its budget, the daily miss rate, the rate per assistant and per model, any recent model shift, and how long missed replies were against the ones you accepted. The learner judges an earlier fix by the rate after it. When a rule keeps failing, it rewrites the rule from the replies you accepted. Each rewrite must pass a replay of past misses before it lands (see **Replaying misses** below).
- **Every reply.** Rules at the start of a session fade in a long chat. The index can start with a short `## Every reply` section (at most 3 bullets). Claude Code gets this section again next to each message through a `UserPromptSubmit` hook. It is plain text, at most 1,300 characters or about 320 tokens, with no extra model call. The learner puts a reply rule there only after you had to repeat it following a rewrite, and cleanup moves it back out when it stops missing (or after a model upgrade stops triggering it).
- **Decisions.** A design choice you made or a review comment you settled goes under `## Decisions` in the note of the feature it belongs to. The learner finds the feature from the work, not from the folder or branch. Assistants can use these lines to warn you before a change that contradicts one.
- **Weekly cleanup and unhobbling.** Once a week, when the queue is empty, one run reads the whole brain. It merges duplicates, removes notes about finished work, moves rules to where they get loaded, and keeps `index.md` as lean as possible. It also audits rules as models improve: it skips and prunes stale model-weakness patches (verification rituals, reasoning scaffolds, generic tool how-tos, emphasis boosters, rigid step-by-step "how" rules where order does not matter) while keeping user preferences, org conventions, safety rules, boundaries, approvals, and settled decisions. A cleanup that does worse on the replay of active-model misses is discarded. The first cleanup runs a week after installation. It also reviews its own results: it reads every repeat from the last 30 days, miss rates by model and any model shift, and how often each tool opened each note in the last 7 days. It also reads every message you sent that week and adds a default for a request you made in 3 or more separate chats that no rule covers (at most 5 per run). `status` prints the reports. To run one now, use `python3 ~/.personal-brain/engine/mind.py cleanup`. `undo` reverts it.

The cleanup uses the learner model at `high` effort. To give it a stronger model, add `cleanup_model` to your local config. Change the interval with `cleanup_days`.

Keep your preferences in the brain only. If the same rules also live in `CLAUDE.md`, `AGENTS.md` or a Cursor rule, the copies drift apart and assistants follow whichever one they read first. Replace those copies with one line that points to `~/.personal-brain/brain/index.md`.

## Replaying misses before rules change

Each miss is saved in `state/replay_cases.json` as a test case. A case holds what you asked, the reply you pushed back on, and the reply you accepted next. The accepted reply is the one before your next message in that chat that is not another miss.

Before the learner or the weekly cleanup commits a change to `index.md`, or to a note that holds a missed rule, the engine replays the saved cases. A judge model (Codex in a read-only sandbox, `low` effort by default) reads the old rules and then the new rules. For each case it picks the reply those rules point to. The two replies keep the same A/B order for both versions. The score is how many accepted replies the rules pick.

- If the new rules score lower, the change does not land. The judge's score moves by 1 or 2 between two runs on the same rules, so a small drop is replayed a second time and only counts if the second replay is lower too. A learner run keeps the old versions of the judged files, and its other edits still land. A cleanup is discarded whole. The commit and `mind.log` record both scores.
- If the judge cannot run, the old rules stay. The brain never changes rules unchecked.
- Scores are cached by the rules' text, so the old rules are usually judged only once.
- Replay cases recorded on a retired model (a model absent from that provider's last 30 model-tagged replies) are skipped, so misses from an older model generation do not block pruning obsolete patches.
- Changes that touch no missed rule land without a replay.

This replaces the earlier guards: the learner no longer waits for about 30 replies before it rewrites a rule. The cleanup's "removed less than 40%" floor now applies only while fewer than 5 cases are saved. With fewer cases, the replay cannot yet catch a wipe. `status` shows how many cases are ready. To use a different judge, add `replay_model` and `replay_effort` to `config.json`.

## Notes that load by folder

A note can list the folders it covers in frontmatter at its top:

```markdown
---
paths: ["~/Desktop/swe/Crisp/**"]
---
# Crisp
```

When an assistant works there, a hook puts the note into the chat. No assistant has to decide to open it. A plain folder or `folder/**` covers everything below it. Globs that would cover your whole home folder or disk are ignored. The learner adds `paths:` when a chat shows where a project lives. You can also add it by hand.

| Assistant | When the note loads |
| --- | --- |
| Claude Code | At session start when the session folder is inside a mapped folder (`SessionStart`). Before a `Read`, `Edit`, `Write`, `Grep`, `Glob` or `Bash` call that names a mapped file or folder (`PreToolUse`). Chats that start in a T3 scratch folder and `cd` into a project use this path. |
| Codex | At session start (`SessionStart`). After an `apply_patch` or shell call that touches a mapped folder (`PostToolUse`). Codex accepts hook context after a tool call, so the note arrives one step later than in Claude. |
| Cursor CLI | At session start, for the workspace folders (`sessionStart`). |
| Cursor app, T3's Cursor provider, Grok CLI, Antigravity | No hook can add context there. Their rule file lists each mapped folder and its note under **Notes by folder**, and the assistant opens the note itself. |

Each note loads once per session, and again after a session start or compaction. Every load is written to `state/path_loads.jsonl`. `status` reports these loads separately from the notes an assistant opened itself. The weekly cleanup reads both reports.

## Run & verify

Each project note can keep a `## Run & verify` section. It lists the exact commands that build, run and check the project, as they last worked. Each command has a short clause on what success looks like:

```markdown
## Run & verify
- Build, install and relaunch: `make dev`; `pgrep -x Crisp` prints a process ID.
- Tests: `make test` exits 0.
```

Every chat is told to run these commands before asking you to check its work, and to ask only about what they cannot check. When a note loads by folder, the section arrives with it.

The learner fills the section from the chats. Claude and Codex transcripts record each shell command's exit status, and the digest marks a command `[ok]` or `[failed]`. The learner saves a command that worked and will be needed again, in its reusable form, without temporary paths or `| tail`. It never saves a failed command or test output. When a chat starts a new project, the learner can create its note with `paths:` and this section.

## Personal lint rules

When an assistant repeats the same code mistake, turn the correction into a check instead of another rule in prose. Personal rules are [ast-grep](https://ast-grep.github.io) rules (one YAML file per rule). They live only in `~/.personal-brain/lint/`, never inside a work repository. Install ast-grep with `brew install ast-grep`.

**Languages.** Rules can be written for Python, JavaScript, TypeScript, React (JSX and TSX), HTML and CSS, and any other language ast-grep parses. A rule for `javascript`, `typescript` or `react` is stored as one `tsx` rule and runs on every `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.tsx`, `.mts` and `.cts` file. CSS rules also run inside an HTML `<style>` block, but JavaScript rules do not run inside an HTML `<script>` block. A rule may miss code next to an old-style `<Type>value` cast in a `.ts` file, because the TSX parser reads that cast as JSX.

**How they run.** After Claude edits a file (`Edit`, `Write`, `MultiEdit`, `NotebookEdit`) and after Codex applies a patch, a hook lints only the touched files, in this order:

1. The repository's own linters, found from their config files: ruff, flake8 or Pylint for Python; ESLint, Biome or oxlint for JavaScript, TypeScript and React; stylelint for CSS, SCSS and Less; HTMLHint or html-validate for HTML; SwiftLint; and RuboCop. Each linter gets only its own file types. It runs from the nearest folder that holds its config, so in a monorepo it runs from the package folder. It uses the repository's own copy first (`node_modules/.bin` in that folder or a parent, or `.venv`). Code you push still follows the team's rules. To name the command for a folder, add `"repo_linters": [{"folder": "~/code/app", "command": ["swiftlint", "lint", "--strict"], "extensions": [".swift"]}]` to `config.json`.
2. Your personal rules, on top. They only add checks. A rule cannot switch a check off, and it never changes how the repository's linter runs.

Problems go back to the assistant as feedback on its edit. Nothing runs until you approve your first rule. To also lint staged files when you commit, set `"lint_on_commit": true` in `config.json`.

**Approving rules.** Nothing is added automatically.

1. An assistant sees the same mistake a second time and runs `mind.py lint propose rule.json`. The proposal states what the rule catches, why, a bad and a good example, and where the mistake was seen (at least twice).
2. The engine refuses the proposal when the bad example is not flagged or the good one is. It then counts how many lines the rule would flag in the current repository and saves the proposal in `lint/proposals/`. Each chat mentions waiting proposals once.
3. You decide. `mind.py lint approve <id>` adds the rule with today's date. `mind.py lint reject <id> --reason "…"` logs it in `lint/rejected.jsonl`, and the same rule is refused if it is proposed again. The background learner cannot approve a rule.
4. `mind.py lint review` shows each rule, how often it fired, and waiting proposals. The weekly cleanup flags rules that have not fired in 30 days until you review them. `mind.py lint remove <id>` drops a rule and keeps its text in `lint/removed.jsonl`. `mind.py lint test` re-checks every rule against its examples.

**Keeping them out of shared repositories.** Personal rules must never reach a shared repository or a pull request. Setup adds two config-based hooks to your global Git config (`hook.personal-brain-guard-commit` and `hook.personal-brain-guard-push`, which need Git 2.54 or later). Setup also proves the guard works by trying a commit in a throwaway repository. These hooks run beside each repository's own hooks, including Husky, and do not replace them. They block a commit or push that contains:

- a file with the personal lint marker (every file in `lint/` has it),
- a copy of a rule, even with the marker removed, or
- anything under a `.personal-brain` folder.

`git commit --no-verify` skips the commit check, but the push check still covers every pushed commit. A pull request can only come from a pushed branch. The assistants' instructions repeat the rule and say that a file a tool needs locally belongs in `.git/info/exclude`, never `.gitignore`. The lint hook itself writes nothing into a repository. If the guard hits an internal error, it lets the commit through and prints a warning, so a bug cannot stop every commit on the Mac.

Cursor's edit hook cannot send feedback to the agent, and Grok and Antigravity have no edit hook. In those tools, personal rules run only through `lint_on_commit` and `mind.py lint check <files>`. The Git guard covers every tool.

## Storage and controls

| Location | Contents |
| --- | --- |
| `~/.personal-brain/brain/` | Local Git repository with preferences and project notes. It starts with no remote. |
| `~/.personal-brain/state/` | Queue, redacted chat digests, logs, and configuration backups. |
| `~/.personal-brain/lint/` | Personal lint rules, proposals, rejections and how often each rule fired. |
| `~/.personal-brain/config.json` | Local settings. Edit this file to select a supported learner model or change run intervals. |
| This template repository | Engine, installer, instructions, and synthetic tests. Personal notes stay outside this checkout. |

Chats use the provider you select in T3. The background learner runs Codex with your account and consumes model usage. It uses excerpts from supported local chat transcripts, including user messages and limited assistant context. Redaction filters known secret formats. Keep credentials out of chat. Routine learning does not upload notes to GitHub. The learner defaults to the model selected by the Codex CLI when launched without user configuration. To select one explicitly, add a `model` field to your existing local config. The default reasoning effort is `medium`. Skill-description edits are opt-in through `skill_roots`.

- **Inspect** — `git -C ~/.personal-brain/brain log -p` shows changes and their model tags. Unknown model information is recorded as unknown.
- **Undo** — `python3 ~/.personal-brain/engine/mind.py undo` reverts the most recent automatic change.
- **Update** — in a Git clone of the shared template, run `git pull --ff-only`, then `./setup`. If you downloaded a ZIP, run setup from a fresh copy. Reinstallation preserves learned notes. A repository created with **Use this template** has its own history and receives updates separately.
- **Pause learning** — set `"enabled": false` in the existing config. To remove all integrations, run `python3 ~/.personal-brain/engine/mind.py uninstall`. Your local notes and history remain.
- **Troubleshoot** — if the initial check fails, start a fresh provider session on the same local Mac user. Check Codex sign-in and hook trust with `/hooks` in Codex. Run `./setup` again after updating the CLI or moving the Python installation. Read `~/.personal-brain/state/mind.log` if learning stops. For remote T3 environments, install on the machine that actually runs the provider.

## Test the engine

Run `make test` (or `python3 tests/run.py`) from this directory. To check with the Python that macOS hooks use, run `make test PYTHON=/usr/bin/python3`. Each test file uses a temporary home, throwaway Git repositories, synthetic chats, and a fake Codex executable. It never touches your real home folder, repositories or model account. `tests/qa.py` covers installation, provider input handling, learning, repeat counting, the reply log, the prompt hook, the weekly cleanup, recovery, undo, and uninstallation. Each `tests/test_*.py` covers one addition below.
