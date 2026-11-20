---
name: tune-brain
description: Apply an explicit request to add, change, or remove a lasting preference, behaviour, or source pointer in the active brain. Use when the user says “Tune Brain” or asks to update what the brain remembers.
---

# Tune Brain

Apply the change during this turn. If the user only names the skill, ask what they want future chats to do differently. A request to discuss a possible change is a discussion.

1. Use the brain folder identified in the current chat's brain instructions. If those instructions are absent, resolve the installed skill directory's symlink. From `<root>/engine/skills/tune-brain/`, open `<root>/brain/index.md`. Confirm that `brain/` is the root of its own Git repository. A template checkout is not a memory store.
2. Read the index and the relevant mapped note. Preserve the user's scope. Put a general preference under **How I work** in `index.md`. Use `projects/<name>.md` for project rules and `topics/<name>.md` for shared topics. These are the note locations supported by the learner. For a new note, add its relative path and when to use it under **Map**. Prefer a pointer to a maintained source when its details can change.
3. Apply the smallest edit that gives the requested result. For a correction or removal, check other active notes for conflicting copies and stale pointers. Keep credentials out. If the active notes already say what the user wants, report that without making an empty commit.
4. Check the diff. Commit only this request's edits in the local brain repository. Preserve other staged and unstaged work, including edits in the same file. End the commit message with `Model: <model id> (effort <level>)`. Use `unknown` for each value the runtime does not supply.
5. Run `python3 "<root>/engine/mind.py" render` with the installed engine for this brain. Verify the commit and that the rendered context contains the rule or its map entry. Report the change, its scope, and the short commit ID. Report any failed step accurately.

A request to remember a behaviour authorizes the local note edit. It does not grant permission to perform future external actions. Removing guidance from active notes leaves earlier commits in local history.
