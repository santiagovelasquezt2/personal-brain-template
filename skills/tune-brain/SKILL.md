---
name: tune-brain
description: Save, change, or remove a lasting behaviour, preference, or source pointer in the active brain. Use when the user states a clear default for future work, even in plain language, or invokes Tune Brain.
---

# Tune Brain

Save a clear instruction for future work during this turn. “From now on, start release notes with user-visible changes” is enough. An instruction for the current task alone applies only to that task. If the user only names the skill, ask what they want future chats to do differently.

1. Use the brain folder identified in the current chat's brain instructions. If those instructions are absent, resolve the installed skill directory's symlink. From `<root>/engine/skills/tune-brain/`, open `<root>/brain/index.md`. Confirm that `brain/` is the root of its own Git repository. A template checkout is not a memory store.
2. Read the index and the relevant mapped note. Preserve the user's scope. Put a general preference under **How I work** in `index.md`. Use `projects/<name>.md` for project rules and `topics/<name>.md` for shared topics. These are the note locations supported by the learner. For a new note, add its relative path and when to use it under **Map**. Prefer a pointer to a maintained source when its details can change.
3. Record when the behaviour applies and what to do. Apply it as a default when it fits, starting now. The current request takes priority. For a correction or removal, check other active notes for conflicting copies and stale pointers. Keep credentials out. If the active notes already say what the user wants, report that without making an empty commit.
4. Check the diff. Commit only this request's edits in the local brain repository. Preserve other staged and unstaged work, including edits in the same file. End the commit message with `Model: <model id> (effort <level>)`. Use `unknown` for each value the runtime does not supply.
5. Run `python3 "<root>/engine/mind.py" render` with the installed engine for this brain. Verify the commit and that the rendered context contains the rule or its map entry. Report the change, its scope, and the short commit ID. Report any failed step accurately.

Use the user's instruction for the local note edit. Use the authorization for each task to decide which actions to take. Removing guidance from active notes leaves earlier commits in local history.
