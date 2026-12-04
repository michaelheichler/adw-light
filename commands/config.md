---
name: config
description: Set a project rule gate, open a timed test window, or set and show the owner keys.
disable-model-invocation: true
argument-hint: "rule NAME off|observe|enforce, tests allow --for 30m, override|fixture|scratch|author add|remove VALUE, prose en|de|en,de|clear, or show"
---

The host hook handles this user command before the assistant responds. Do not call a tool or edit a file for this command.

Gate and window forms:

- `rule NAME off|observe|enforce` sets one rule gate.
- `tests allow --for 30m` opens a test window of at most eight hours.
- `contract add|remove STRING` edits the contract strings.

Owner key forms:

- `override add GLOB LANGUAGE` and `override remove GLOB` edit `language_overrides`, which map a file pattern to a Linguist language name.
- `fixture add|remove PATH` edits `fixture_paths`.
- `scratch add|remove PATH` edits `scratch_roots`.
- `author add|remove NAME` edits `human_authors`.
- `prose en`, `prose de`, `prose en,de` or `prose clear` sets `prose_languages`.
- `show` prints all five owner keys, and `override show`, `fixture show`, `scratch show`, `author show` or `prose show` prints one key. The show form writes nothing.

The hook refuses a bad value with a non-zero exit and leaves the config file as it was. Each write stores the SHA-256 of the written file. When the file no longer matches that hash, session start shows one note, and the changed file still applies.

If the hook did not report a result, tell the user to check that the plugin hooks are active.
