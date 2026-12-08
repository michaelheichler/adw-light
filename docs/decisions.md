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

## 0.1.5 owner rulings

The next entries record the owner rulings of 2026-12-07 for release 0.1.5. They follow a PHPStan block on `/** @param list<Rect> $rects */` and a grilling session on the wider design. The owner confirmed the full design with "Both yes, approved". The plan is `.scratch/release-0-1-5/plan.md`.

## One comment rule for all source code (owner, 2026-12-07)

Every language follows the same comment rule, Python included. The owner said: "All Sourcecode is treated the same: One liner comments, max 60 chars are ok (or what we had in ADW)".

- A normal comment is one line of at most 80 characters. It states a WHY or fits one of the six shapes. A WHAT comment still blocks.
- `added_comment`, `added_docstring` and the strict Python path leave the engine.
- The lead kept the 80-character cap. See the entry on the cap below.

## A doc comment may hold 4 prose lines and 100 words (owner, 2026-12-07)

The one-line rule stays for normal comments, but documentation gets room. The owner said: "in code, we do not write something over >4 lines of text or over i think 100-150 words per DOC line, and it stays clear technical".

- A doc comment or a Python docstring may hold at most 4 prose lines and 100 words.
- A bare tag line does not count. A tag line with a description counts.
- The rule `doc_comment_size` blocks a doc comment over either limit.

## Doc detection reads the code, not documents (owner, 2026-12-07)

The owner said: "Java, Kotlin, Python.. no matter what, the detection of the codebase should go dynamically. Not depending on other documents".

- ADW walks the cached tree-sitter tree itself. A comment is a doc comment when it opens with `/**`, `///`, `//!` or `/*!` and its next named sibling is a declaration.
- The owner rejected the pack `process()` DOC label, because it returns Block for Java and nothing for Kotlin.
- The suffix tables and the repo-document gate for doc detection go. No language gets a repo-document gate.

## A comment made only of tag lines passes (owner, 2026-12-07)

A comment such as `/** @var list<Rect> $rects */` passes anywhere, in every language. The check has no language list. This ruling closes the PHPStan case that started the release.

## The CLAUDE.md ban on Python comments goes (owner, 2026-12-07)

The line "No new comments or docstrings in Python source" in the project CLAUDE.md came from a rogue agent. The owner never made that rule.

- The line leaves CLAUDE.md and one line states the one comment rule in its place.
- The Python rule goes everywhere, the adw-light repo included. No project config switch keeps it.
- The contract text in `hookio.py` changes in the same commit.

## What ADW cannot enforce reliably only warns (owner, 2026-12-07)

The owner said: "what we not can enforce reliable gets only a warning, never a block". Every check in this release follows that rule. A directive look-alike that ADW cannot confirm gets the observe rule `unconfirmed_directive`.

## Passive voice only warns (owner, 2026-12-07)

The owner said: "I would not block anymore passive voice but make it as a warning and recommendation only". The gate of `passive_voice` changes from enforce to observe in every file kind.

## Doc prose gets ASD-STE100 checks (owner, 2026-12-07)

Doc prose may describe the API. It gets the normal prose rules and ASD-STE100 structure checks. The sources are github.com/danyuchn/asd-ste100-skill and the ASD-STE100 Issue 8 PDF.

- In doc comments these checks block a sentence over 25 words and a paragraph over 6 sentences. They also block a contraction, a progressive tense and a present perfect. A gerund phrase only warns.
- The same checks also warn in other prose, as observe rows.
- ADW skips the STE dictionary check, because 77 percent of real docs fire on it.

## A tool-switch shape replaces the directive regexes (owner, 2026-12-07)

One general shape recognizes tool switches such as `eslint-disable-next-line`. It replaces the 26 hand-typed regexes. Hand-typed lists let ESLint directives pass while PHPStan, Psalm and PHPCS blocked.

- Three small word lists live as data in `comment_shape_words.json`.
- A reason after a directive must state a WHY on its own.
- About 5 exact data forms keep MARK, Docker `syntax=`, shellcheck `shell=`, pragma allowlist and the ADW marker passing.
- A look-alike such as `istanbul ignore next` only warns.

## Every message follows ASD-STE100 procedural style (owner, 2026-12-07)

The owner called STE style messages "the most important part that got ignored in ADW". Every block and warning message says what is wrong, where, and gives one instruction.

- A test runs ADW's own STE rules over all English messages. The owner approved this as an exception to the no-text-tests rule.
- The message rewrite is commit 2 of the release. Commit 1 holds the comment, doc, directive and session-start work.

## Grammars and Linguist data come at session start (owner, 2026-12-07)

The owner said: "network calls when working with agents are necessary... on session start (not at runtime) ADW should check the files, download the grammar file and prepare for this repo". He also said that network calls are fine because "we are not nasa space center".

- At session start a detached job downloads the grammars of the repo and checks Linguist on GitHub once a day.
- Detection stays per file. There is no session stack label.
- The pack version stays pinned per release.

## Gates stay as they are, then get measured (owner, 2026-12-07)

The owner kept the existing gates. They get measured first and refined after that.

## The owner approved the ten design points (owner, 2026-12-07)

The owner confirmed settled design points 1 to 10 of the brief with "Both yes, approved". Point 10 bans per-language tables, suffix lists and repo-document gates in the touched code.

## 0.1.5 lead decisions

The next entries record the lead decisions of 2026-12-07 in plan sections 9 and 11.

## Version 0.1.5 ships as two commits (lead, 2026-12-07)

The release is 0.1.5. Commit 1 holds the comment, doc, directive, gate and session-start work. Commit 2 holds the message rewrite. The lead asks the owner before any push or deploy.

## The tag shape `@template T of object` stays unrecognized (lead, 2026-12-07)

The tag-line check misses `@template T of object`. The lead accepted the gap.

## unresolved_doc_reference becomes observe (lead, 2026-12-07)

The rule leaves `STRICT_HARD_BLOCK_RULES` and `BLOCK_RULES`, and its gate changes from enforce to observe. Once the rule reaches every language, ADW cannot resolve cross-file links such as `[Vec]` in rustdoc reliably. The lead reports this to the owner.

## The comment character cap stays at 80 (lead, 2026-12-07)

`COMMENT_CHAR_CAP` stays at 80. The owner said "max 60 chars are ok (or what we had in ADW)", and the lead chose the existing ADW value.

## The contract text changes in commit 1 (lead, 2026-12-07)

The Code paragraph of the contract text in `hookio.py` drops the ban on Python comments. It states one rule for all source code, the doc limits and the tag-only pass. The text stays under `CONTRACT_MAX_CHARS`.

## Doc STE checks get their own doc_* rule names (lead, 2026-12-07)

The doc STE checks use the names `doc_sentence_length`, `doc_paragraph_length`, `doc_contraction`, `doc_progressive_tense`, `doc_present_perfect` and `doc_gerund_phrase`. The existing `ste_*` rules keep their observe gates outside doc comments, so the release adds no new gate surface for them.

## Doc detection is a separate walk (lead, 2026-12-07)

The doc walk runs over the cached tree and does not live inside `_TreeWalk.visit`. The `Layer` and `Node` shapes stay unchanged, and `comment_kind` keeps its risk level. The measured cost is 0.3 ms to 11 ms per file.

## The directive module keeps its file name (lead, 2026-12-07)

The tool-switch parser stays in `comment_directives.py`, so `engine/SOURCE.json` keeps its entries.

## Tag-line and switch checks apply anywhere (lead, 2026-12-07)

Both checks apply to any comment, attached to a declaration or not. Inside a comment the switch check runs first and the tag check second.

## PyYAML gets pinned for the Linguist rebuild (lead, 2026-12-07)

The Linguist rebuild parses YAML, so `engine/requirements.txt` gets a pinned PyYAML. The owner allows third-party libraries. The pin change makes the engine venv rebuild once on every machine.

## A new language index takes effect at the next session start (lead, 2026-12-07)

The setup job stages the new index. `SessionStart` promotes it. Running sessions pick it up at their next hook.

## Python section headers count as tag-only lines (lead, 2026-12-07)

In Python docstrings, section header lines such as `Args:` and `Returns:` count as tag-only. Their entries count as prose lines. The lead measures stdlib docstrings during verification and reports the share over the cap.

## SLASH_COMMENT_LANGUAGES goes (lead, 2026-12-07)

The owner ruled against any inflexible hard-coded list, so the table in `comment_shapes.py` goes. Inline comments come from the comment nodes of the grammar layer when that layer is precise. Without a precise layer, inline `//` comments stay unchecked, and the existing `comments_unchecked` note records it.

## doc_present_perfect reuses _compound (lead, 2026-12-07)

The rule reuses `_compound` from `ste_rules.py` unchanged. STE Rule 3.2 bans the past perfect too, so the wider match is correct.

## The four new STE checks also run in other prose (lead, 2026-12-07)

The paragraph, contraction, progressive and gerund checks also run outside doc comments, as observe rows under `ste_*` names. Inside doc comments the `doc_*` rows block, except `doc_gerund_phrase`.

## English messages move into one data module (lead, 2026-12-07)

English actions live as strings in about 26 modules today. They move into one data module next to the catalog, so `catalog.py` and the rule modules read the same text. The commit 2 test reads every message from that code and never from a copy.

## doc_comment_size stays enforce and unlocked (lead, 2026-12-07)

The rule has gate enforce and sits outside `STRICT_HARD_BLOCK_RULES`. A project config can tune it like other measured rules.

## The lead accepts the `//go:generate go run x.go` gap (lead, 2026-12-07)

The tool-switch shape rejects `//go:generate go run x.go`, because two plain words follow a joined token. The release notes name this gap.

## A directive reason now meets the full comment rules (lead, 2026-12-07)

A reason after a directive passes the same rules as any other comment. The owner ruling settles this. The test that pinned `// @ts-expect-error the vendor typings omit the retry field` as shape-free changes to match.

## QA runs two rounds over the whole commit (lead, 2026-12-07)

QA runs after the tests land, over the whole diff of commit 1, and not per work package. Round 1 is Sol xhigh and round 2 is Luna xhigh. A third finding goes to one Opus high agent. Commit 2 gets its own two rounds.

## Implementers work in worktrees and the lead commits (lead, 2026-12-07)

The lead creates the worktrees under `.worktrees/`. Implementers work there and do not commit. The lead reads each handback, checks its quotes and commits on the work branch.

## WP-K fixed the Craftsman findings instead of asking the owner (lead, 2026-12-07)

Craftsman PY001 and PY002 flagged eight functions that already existed. The lead held an owner question about them. The Voice Box hub kept that question as a policy request, so WP-K refactored the code and cleared all eight findings. The scan output stayed byte-identical, and WP-K merged at 16f6a81. The source is the memory file `doc-comment-rulings-0-1-5.md`. It points to the memory note `checks-fix-not-ask`: a failed check gets a code change and not a request to relax it.

## The test writer deleted three duplicate WhyOnly classes (lead, 2026-12-07)

Three `WhyOnly*` test classes duplicated other tests. Test writer E deleted them under the rule that the test writer may delete tests that only check a removed or duplicated rule. The source is the memory file `doc-comment-rulings-0-1-5.md`.

## 0.1.5 fix round 1 decisions

The next entries record the lead decisions after QA round 1 (plan section 11, "Fix round 1 lead decisions").

## A write after cd into the temp folder passes (lead, 2026-12-07)

The seal denied `cd "$TMPDIR/x" && cat > .agent-discipline.json` because the cwd tracker anchored the cd segment in the project folder. The absolute spelling of the same temp file passed, so the deny was a misread.

- Both cwd trackers (`update_policy._next_shell_cwd` behind `_segment_cwds`, and `cd_landing._cd`) now use the trusted TMPDIR resolution.
- The old anchoring and its deny stay when the command rebinds TMPDIR, the operand is unresolved, or the folder is missing. They also stay when the target sits inside the project or outside the temp roots.

## A grammar lookup during a scan reads the cache only (lead, 2026-12-07)

A cache miss gives `download_pending` and the `comments_unchecked` note. A language first seen mid-session stays unchecked until the next session start. This follows the owner ruling that downloads run at session start and not at runtime.

## FX-2 may change markup.py and punctuation_scan.py (lead, 2026-12-07)

Quadratic HTML regexes in those two files caused most of the Q1-6 stall, so FX-2 rewrote them together with the rest of the stall code.

## scan_all keeps its two keyword-only options (lead, 2026-12-07)

The signature keeps `document` and `hidden_ranges`. It is the documented hook contract, `pre_commit`, `prompt_submit` and `doc_prose` use the options, and 14 test modules call it. Its one WARN-PY001 row stands.

## Fix packages clear Craftsman rows in files they touch (lead, 2026-12-07)

Each fix package clears PY001, PY003 and NEST001 in the files it touches, with no behaviour change. It uses no suppression marker and no `.craft-rules.yml` scoping.

## The gate checks Python payload writes to the state or install folder (lead, 2026-12-07)

Heredoc and `-c` Python writes to the ADW state or install folder passed with no row, while the Python tool and `echo >` denied. FX-3 routes them through the same protected-path check as the Python tool.

## pre_bash.py keeps its older Craftsman rows for now (lead, 2026-12-07)

FX-3 touches `pre_bash.py` only to drop the dead `config` argument of `command_findings`, and FX-3b changed two more lines there. The 10 PY001 and 5 NEST001 rows already in the file stay. Clearing them is a separate refactor of the main Bash gate, and it is too big for a fix round before QA round 2.

## temp_scope keeps two public signatures (lead, 2026-12-07)

`outside_project_temp(path, cwd, *, roots=None, project=None)` has 17 call sites and a CRITICAL GitNexus rating. `landing_directories(segments, cwd, resolve=None, *, created=frozenset())` has a HIGH rating. Both keep their keyword-only options, for the same reason as `scan_all`. `temp_scope.py` keeps that one WARN-PY001 row.

## Node payload writes to the state folder stay a known limit (lead, 2026-12-07)

`node_payload.can_node_write` says only whether a payload writes and names no target. A `node -e` write to the state or install folder therefore passes with the existing not-checked row, as the 0.1.4 "fail closed only on crash" ruling defines. A fix needs a JavaScript target reader, which is new scope, and a text match on the state path would be guessing. The release notes list the limit.

## 0.1.5 fix round 2 decisions

The next entries record the owner rulings and lead decisions of 2026-12-08 (plan section 11, "Release resume checks"). Two owner rulings came as "yes fix it" and "Fix it now".

## Two 0.1.4.1 bugs get fixed in 0.1.5 (owner, 2026-12-08)

The owner ruled "yes fix it" for two bugs that already shipped in 0.1.4.1.

- A brace group can hold a quoted item, an escaped item, a sequence range or a list over the limit. These no longer hide a target from the state, install and test guards. Before, `rm -rf <state>/{'x',y}` gave no `state_deletion` row.
- A run of dotted abbreviations such as "u. a. z. B." stays one sentence. Before, the sentence splitter cut the text after each abbreviation.

## Program output in the temp folder is not agent prose (owner, 2026-12-08)

The batch hook no longer scans a temp file as agent prose when the same command proves that the file holds only program output. GitNexus stdout redirected into a file got blocking `banned_dash` rows before. Tool output is not agent prose.

The lead added a rule after QA: deny by default. Only one command shape skips the scan.

- The command starts with an untouched program, or an interpreter plus a script.
- Only plain filter stages follow, and they take no file operand.
- The only redirects are `>`, `1>`, `2>`, `2>&1`, `>&2` and `1>&2`.
- The command holds no assignment, function, alias, wrapper, `exec`, `eval`, `xargs` or substitution.

A script that any agent of the session wrote, or that the same command writes, counts as agent text, and its target stays scanned. An untouched script such as `.gitnexus/run.cjs` still counts as a program. Known limits: a script written in an earlier session, and `python3 -m <module>`.

## Removing a temp copy of the config passes (owner, 2026-12-08)

The owner said "Fix it now". Removing a throwaway temp copy that holds `.agent-discipline.json` through `$TMPDIR` passes in 0.1.5. Removing or writing the config file itself stays sealed. Installed 0.1.4.1 denied the removal with `config_seal`.

Main already allowed it, so the code needed no change. `tests/test_r015_misread_fixes.py` pins both sides.

## Repo-building test cases expect the comments_unchecked note (lead, 2026-12-08)

The expectations in `test_repo_building_rules` now include the `comments_unchecked` note for bats and JavaScript files. The test home holds no grammar cache, and scans read grammars from the cache only. The same five cases failed on ebbf256, so the new note, ruled in Q1-8, explains them and no code fault does.

## 0.1.5 message rewrite decisions

The next entries record the lead decisions and owner rulings of 2026-12-08 for commit 2 of the release, the message rewrite (plan section 11, from "WP-D started").

## The message rewrite follows four rules (lead, 2026-12-08)

The inventory (TASK-060) found 1139 message records, and 833 of them reach the agent or the user. The lead settled four points before the rewrite started.

- One verb with alternative objects is one instruction. Two different actions joined by "or" are two instructions.
- Catalog descriptions that no code reads (259 of them) stay as they are. The message test skips them.
- One pure-data module, `engine/lib/catalog_actions.py`, holds `ACTIONS`, `VARIANTS` and `NOTICES`. Strict accessors read them, and a missing key raises an error. A shared `CountedNoun` picks the singular or plural form of a count. The message test reads every text from this code.
- The message test fails on any `block` outcome under `DEFAULTS`, and the rewrite aims for zero rows. The contract text keeps its role as the preamble that agents read. It gets the STE sentence rules and not the three-part pattern.

## Craftsman rows in files the rewrite touched (owner, 2026-12-08)

The owner ruled twice on the old Craftsman rows in the files that the rewrite changed.

- First ruling: "Fix rows in edited functions". The rewrite clears the rows inside the functions it changed, with no behavior change. The other old rows stay for release 0.1.6. TASK-061 fixed 10 rows and left 85.
- Second ruling: "Fix the 16 now". The Craftsman stop hook blocked every turn end on 16 kept PY001 and PY002 rows. Only a fix or a marker clears them, and the rules ban markers. A behavior-neutral pass cleared all 16 with no marker, and it merged at eee6118.
- NEST001 and PY003 rows do not block. They stay for a 0.1.6 cleanup release.

## Held reports, report lines and parsed strings (lead, 2026-12-08)

QA round 1 found that stripping the report line from a held reason also dropped the reference that keeps the report from pruning.

- Held reports keep their reference. ADW saves the report paths under `held_reports`, so the report of an unresolved blocker survives pruning. The probe kept 8 of 8 reports, against 0 of 8 before. State from 0.1.4.1 still reads.
- The report-line regex `REPORT_LINE_RE` in `blocker_state.py` reads singular and plural forms in English and German. It reads "1 more finding:", "N more findings:" and the old "1 more findings:", and both German forms.
- Strings that programs or tests parse stay unchanged. For example, "unreadable hook payload" keeps its text, because code compares it by equality.
