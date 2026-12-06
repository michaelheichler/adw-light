# Decisions

Owner decisions that shape ADW Lite. Each entry names the date, the decision and the reason.

## Broad exception handlers in the language layer (2026-11-25)

The language layer keeps its five broad exception handlers. ruff.toml ignores the broad-except rule for that one file and nowhere else.

- Each handler falls back to the lexer or to a stderr note. The scan then runs with lower precision, so no finding slips through.
- The tree-sitter language pack raises error types that it does not document. A narrow list of exceptions could let an unknown one crash the hook.
- The other broad handlers in the engine stay open for review case by case. This decision does not cover them.

## Prose a shell command writes gets checked after the command (2026-11-26)

ADW Lite no longer refuses a shell command only because it cannot see what the command writes. After each shell command it compares test files and scanned files with a snapshot taken before the command.

The 0.1.3.5 ruling at the end of this file removed this check again.

- A test change by any agent other than adw-test-writer blocks the next step. So does new prose that breaks a rule.
- The eight write-visibility refusals end. So do the 100-character shell write cap and the refusal of script files such as python3 file.py.
- An open tests window exempts the check, the same way it exempts the check before the run.
- The release keeps the refusal of unreadable scripts until this check lands on main.
- While the live gate refuses node, agents may use rg in place of GitNexus to find callers.

## Literal text in f-strings counts, and the owner approves contract strings (2026-11-26)

The wording test rule now judges every literal text part of an f-string and of a plus chain. Another program reads some asserted strings, for example VyOS commands. The owner approves those strings as exact templates in the project config through /adw-light:config.

- {} in a template stands for one value.
- Agents cannot add an entry. The seal compares the new key with the file on disk.

## Agents may not change the governing config, but may change thresholds (2026-11-26)

The config seal stops agents from creating a governing config or changing its enforcement keys by any shell route. Thresholds such as max_rows and list_item_cap stay open to agents.

## The full suite must finish in under five minutes (2026-11-26)

A release needs the full suite to finish in under 300 seconds on a quiet Mac. The test writer may delete a test whose only check is a rule that the release removes. A test that also checks a detection rule or a test-write block keeps that check.

## The full suite runs once per release (2026-11-27)

The owner accepted a full suite of about 316 seconds for 0.1.3. The target stays under five minutes.

- A commit, push and release sequence gets one full suite run. That run is tools/run_tests.py, which writes the pass stamp.
- Runs of single test modules are always allowed, because they are quick.

## Portable home paths only get a note (2026-11-27)

A path under ~/ that is the same on every machine, such as ~/.claude/settings.json, gets the observe-only note hard_coded_system_path. A path that names a real user home stays a hard block.

## 0.1.3.5: no guessing in ADW (owner, 2026-11-27)

The owner ruled that ADW must not guess, and that the guessing parts get removed instead of fixed. ADW no longer decides who changed a file from timing windows or from before-and-after snapshots. The after-run snapshot comparison, its held rows, the after-run blocker, the explained-writer records and every release rule built on them leave the engine. Checks stay where the actor is certain: Write and Edit, shell writes whose target ADW parses, and the scan of content an agent commits. A commit of test content is not a test write. ADW blocks test writing only at the moment a non-writer writes.

## A commit ADW cannot read passes with a note (owner, 2026-11-27)

Since 0.1.3.5, a commit whose content ADW cannot read before it runs passes unscanned. The owner chose to let it pass with an observe-only note in the ledger. It never blocks. The note lands with the 0.1.4 work, planned in VBW (.vbw/spec.md). The old plan lives in the archive at ~/Development/archive/adw-light/scratch/release-0-1-4/guess-to-know.md.

## A hook crash fails closed (2026-11-27)

A hook that raises an exception never lets its gate pass. All ten hook events return a fail-closed answer when that happens.

- A crashing PreToolUse denies the tool call.
- A crashing Stop, SubagentStop or UserPromptSubmit blocks the turn.
- A crashing PostToolUse or PostToolBatch returns an error context and a system message.
- A crashing SessionStart or SubagentStart returns an error context.
- A crashing PostToolUseFailure or SessionEnd returns an empty response.

## A run-out budget, a limit or unreadable input reports not checked (2026-11-27)

Missing knowledge does not crash the hook. A scan that exhausts its budget, a search that passes its limit, or state ADW cannot read each gets one `not_checked` ledger row. The step then continues. The reason names the cause:

- `time_budget` or `size_budget`: a language file outgrew the parser time or size budget. It gets one row and ADW allows the tool call.
- `diff_budget`: the diff against committed content reached its budget. The file gets one row, keeps no owned finding and keeps the inherited findings.
- `search_limit`: a fixture search passed its limit. The file gets one row, and its prose findings become report-only.
- `stop_scan_cap`: the Stop scan reached its time cap. Each unscanned file gets one row and ADW releases the turn, while files scanned before the cap keep their verdict.
- `held_state_unreadable`: ADW could not read a held verdict, a blocker state or a journal file. It releases the turn with one row and leaves the damaged file as it is.
- `unresolved_test_targets`: a test command names targets ADW cannot resolve. The command gets one row and ADW allows it, while a resolved test write by a non-writer still gets the test write gate.

The clock decides whether a scan finishes. It never decides whether a step passes, so the same input gives the same decision on a fast clock and on an expiring one.

Every such row has the same seven fields, `ts`, `session_id`, `hook`, `event`, `outcome`, `path` and `reason`, and its `event` and `outcome` both say `not_checked`. `path` names the file, or the command for `unresolved_test_targets`. The `unresolved_test_targets` row adds an eighth field, `rule`, set to `test_write_gate`, so the ledger files the skipped command under the test write gate that could not check it.

## The main session edits CLAUDE.md, not a plan (2026-11-27)

The owner set the same rule for CLAUDE.md line 46 (D5). A hook crash fails closed, and a run-out budget, a limit or unreadable input reports not checked and passes. Git ignores CLAUDE.md and `.claude/rules`, so no plan carries them. The main session edits CLAUDE.md on disk after this phase passes (D6).

## A block opener in plain code is not a comment (0.1.4.1, 2026-12-06)

When a tree-sitter grammar reads the whole file, a `/*` or `<!--` opens a comment only when that comment fits the grammar. Before, `rm -rf /var/lib/apt/lists/*` in a Dockerfile opened a block comment that ran to the end of the file. Every later line then counted as a comment that restates the code, and ADW refused the edit.

- The comment must end inside the smallest named syntax node around its opener. A Dockerfile glob sits in a shell fragment that ends at the line end, so it is not a comment. A real C or Rust block comment sits in a comment node, so it is.
- A comment without a closer counts in two cases. It starts inside a grammar comment that runs to the end of the file, or its node runs to the end of the file. An unclosed `<!--` in a PHP template keeps its finding, because in HTML it turns the rest of the page into a comment.
- `#` and `//` outside a comment node still count. A Dockerfile or Makefile hands such a line to the shell, where `#` starts a real comment.
- A file whose parse has errors gets the same correction in its second lexer reading, except where the comment overlaps the error region.
- Files with HTML script regions and languages without a grammar keep the old lexer reading.
