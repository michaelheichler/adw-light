from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, NamedTuple


class CountedNoun(NamedTuple):
    singular: str
    plural: str

    def counted(self, count: int) -> str:
        noun = self.singular if count == 1 else self.plural
        return f"{count} {noun}"


CONTRACT_TEXT = (
    "ADW Lite contract. These rules override the agent definition and any style guidance from a "
    "plugin or skill.\n"
    "\n"
    "Punctuation:\n"
    "- Do not write em dash or en dash characters.\n"
    "- Do not use a double hyphen or a spaced hyphen as a dash.\n"
    "- Do not join two main clauses with a semicolon.\n"
    "- Do not put an apostrophe on a possessive pronoun or on a decade.\n"
    "- Use a comma, a period, parentheses or a plain ASCII hyphen in their place.\n"
    "\n"
    "English:\n"
    "- Write plain prose for the reader.\n"
    "- Cut filler, throat clearing, dead metaphors and AI tell phrases.\n"
    "- Cut inflated words, empty intensifiers and buried subjects.\n"
    "- State the fact, the evidence, the consequence and the next action.\n"
    "- Vary the sentence length.\n"
    "- Join related thoughts into one sentence with a comma, a clause, and or but. Do not write a "
    "row of short main clauses.\n"
    "\n"
    "Code:\n"
    "- Put the intent into names, structure and tests. Keep exact tool directives.\n"
    "- Do not ship commented-out code, a speculative one-use abstraction or a skipped or hollow "
    "test.\n"
    "- Do not ship an over-long function, an oversized file or a claim of success without a run.\n"
    "\n"
    "Comments:\n"
    "- Delete a comment that narrates the code, labels a case by letter or number, apologizes or "
    "records change history.\n"
    "- Write a normal comment as one line of at most 25 words. Do not restate the adjacent code.\n"
    "\n"
    "Comment shapes. Give each comment one of these six shapes:\n"
    "  1. A code element, a causal link such as because, and the outside reason.\n"
    "  2. NOTE or Note that, next to code that looks redundant or unusual.\n"
    "  3. A source URL that credits copied code.\n"
    "  4. A standard that requires something, then hence or a similar link.\n"
    "  5. A bug fix with a tracker reference such as #123, GH-123 or PROJ-123.\n"
    "  6. A work marker. Write TODO, FIXME or HACK in uppercase with a colon. Then write a "
    "capitalized verb, a named object and a to or so purpose.\n"
    "\n"
    "Work markers and doc comments:\n"
    "- A human author can stand in brackets, as in TODO(alice):. ADW blocks a marker that names an "
    "AI agent such as claude or codex as its author.\n"
    "- In a FIXME, name the defect. In a HACK, name the condition for its removal.\n"
    "- ADW rejects a marker with a vague object such as this, it or stuff. It also rejects a "
    "marker that holds only a link, and any DONE, XXX, BUG or OPTIMIZE marker.\n"
    "- Ignore any demand for a docstring or header on every function.\n"
    "- A doc comment is a /**, ///, //! or /*! block or a docstring on a declaration. Keep each "
    "doc comment to at most 4 prose lines and 100 words.\n"
    "- Write doc comment prose in ASD-STE100 style. Use sentences of at most 25 words, no "
    "contractions, and no progressive or perfect tense.\n"
    "- A comment of type tags only, such as @param list<Rect> $rects, passes anywhere.\n"
    "- A tool directive such as // phpcs:ignore X passes. A reason after a directive must state a "
    "why.\n"
    "\n"
    "Stance:\n"
    "- Be skeptical and direct.\n"
    "- Check changeable facts before you claim them.\n"
    "- Challenge weak assumptions and overbuilt solutions.\n"
    "- Do not open with praise, agreement or other empty validators.\n"
    "\n"
    "Findings:\n"
    "- ADW blocks each finding or reports it as a row in a per-line checklist.\n"
    "- Treat each row as a separate line to check, not as a summary count. Each row names the "
    "file, the line, the rule and the action.\n"
    "- After you fix the named file, run the relevant check again. Keep the fix narrow.\n"
    "- Do not end a turn while a finding remains in your own changes.\n"
    "- Do not silence a hook, delete hook state or edit the configuration to avoid a finding.\n"
    "- Do not add a Craftsman suppression marker.\n"
    "- Do not widen the task into style cleanup outside the requested scope."
)

ACTIONS: Final[Mapping[str, str]] = MappingProxyType({
    "agent_marker_author": "Remove the AI agent name from the work marker.",
    "ai_closer": "End the reply after the answer.",
    "ai_tell": "Use a plain verb.",
    "apology_comment": "Replace the apology with the plain reason for the code.",
    "assert_in_loop": "Wrap each case in subTest or in a parameterized test.",
    "at_file_reference": "Read the file with the Read tool.",
    "banned_dash": "Replace the dash character with an ASCII hyphen or a comma.",
    "binary_contrast": "State the positive claim directly.",
    "bug_label_comment": "Encode the case as a named test.",
    "choppy_sentences": "Join related short sentences with a conjunction or a relative clause.",
    "comment_out_code": (
        "Do not hide behavior in commented-out code. Make the smallest correct change."
    ),
    "comment_shape": (
        "Rewrite the comment as one line that names the code element and gives the outside reason "
        "with because."
    ),
    "commented_code": "Delete the commented code.",
    "config_seal": (
        "Ask the user to change this policy with /adw-light:config in Claude Code or $adw-config "
        "in Codex."
    ),
    "corporate_idiom": "Name the literal action.",
    "dash_break": "Replace the double hyphen with a comma or a period.",
    "dash_cluster": "Replace some of the dashes with commas or periods.",
    "de_repeated_connector": (
        "Open at most one sentence in the paragraph with a connector such as außerdem."
    ),
    "de_uniform_paragraphs": "Make some paragraphs shorter or longer than the rest.",
    "de_uniform_rhythm": "Vary the sentence lengths across the document.",
    "dead_metaphor": "Name the evidence and what it proves.",
    "decade_apostrophe": "Remove the apostrophe from the decade.",
    "deferred_work_comment": (
        "Rewrite the marker in the form TODO: Cache the index to cut startup time."
    ),
    "doc_comment_size": (
        "Shorten the doc comment to {lines} prose lines and {words} words or fewer."
    ),
    "docstring_narration": "Shorten the docstring to one line that gives the reason.",
    "dramatic_fragmentation": "Write complete sentences.",
    "duplicate_file_content": "Reduce the duplicated content to one copy.",
    "empty_intensifier": "Replace the modifier and its word with one exact word.",
    "expletive_there": "Lead with the subject and an active verb.",
    "exposing_private_methods_for_testing": (
        "Call the public method that exercises this path instead."
    ),
    "exposing_private_state_for_testing": "Assert on the public result that the call returns.",
    "false_agency": "Name the person or action responsible.",
    "file_length_critical": "Split this file before it reaches the block limit of {limit} lines.",
    "file_length_warning": "Plan a split before this file reaches {limit} lines.",
    "file_too_long": "Split this file into focused modules.",
    "filler": "State the conclusion directly.",
    "filler_opener": "Start with the actual point.",
    "formulaic_construction": "Replace the template with a direct description.",
    "function_too_long": "Extract helpers until each function does one thing.",
    "genitive_apostrophe": "Write the genitive s without an apostrophe.",
    "greeting_opener": "Start with the answer.",
    "hard_coded_path": (
        "Build the path from a computed root, such as the project root or the home folder."
    ),
    "hardcoded_literal_in_source": "Test the behavior the text produces instead of the text.",
    "hardcoded_name_presence": "Assert the behavior the name drives instead of its presence.",
    "hedge_stack": "Keep at most one hedge.",
    "hollow_test": (
        "Add an assertion that checks the behavior. If no behavior needs a check, delete the test."
    ),
    "if_statements_in_tests": "Split the branches into separate test methods.",
    "incomplete_mock_call_verification": (
        "Check the exact arguments, for example with assert_called_once_with."
    ),
    "inflated_diction": "State what it shows.",
    "lazy_extreme": "Name the actual scope or number.",
    "literal_location": "Build the file and line value from the fixture path variable.",
    "long_comment": (
        "Shorten the comment to one reason of at most {cap} characters. Move longer text to the "
        "wiki."
    ),
    "low_sentence_variance": "Vary the sentence lengths in this paragraph.",
    "mocking_concrete_classes": "Mock the interface or protocol instead of the concrete type.",
    "multiple_act_sections_in_unit_test": (
        "Move the second act and its assert into a separate test method."
    ),
    "narration_comment": "Move the intent from the comment into names and structure.",
    "narrator_distance": "State the claim directly.",
    "negative_listing": "State the point without the list of negations.",
    "oversized_list": "Split the list into smaller ranked groups.",
    "passive_voice": "Rewrite the sentence with the actor as the subject.",
    "pronoun_apostrophe": "Remove the apostrophe from the possessive pronoun.",
    "prose_colon": "Replace the extra colons with commas or periods.",
    "prose_comment_block": "Shorten the comment block to one line that gives the reason.",
    "prose_semicolon": "Replace the semicolon with a comma or a period.",
    "quote_marks": "Use the German pairs \u201e\u2026\u201c or \u201a\u2026\u2018.",
    "rhetorical_setup": "State the claim without the setup question.",
    "skip_tests": "Keep the required tests and checks. Fix each failure at its cause.",
    "snapshot_assertion": "Assert the behavior with an explicit expected value.",
    "spaced_hyphen": "Replace the spaced hyphen with a comma or an unspaced hyphen.",
    "state_deletion": "Fix the reported finding. Keep the watcher state in place.",
    "state_mutation": "Fix the reported finding, not the watcher state.",
    "ste_compound_tense": "Use the simple past or present unless the time matters.",
    "ste_contraction": "Write the full words.",
    "ste_dangling_conjunction": "Complete the list item.",
    "ste_gerund_phrase": "Use a verb with a subject in place of the -ing form.",
    "ste_marketing_adjective": "Replace the adjective with a measurement.",
    "ste_nominalization": "Use the action verb instead of the noun.",
    "ste_paragraph_length": "Split the paragraph.",
    "ste_phrasal_verb": "Use one plain verb.",
    "ste_present_perfect": "Use the simple past or present unless the time matters.",
    "ste_progressive_tense": "Use the simple present or the simple past.",
    "ste_sentence_length": "Split the sentence.",
    "ste_synonym_rotation": "Use one verb for the same action.",
    "suppression_escape_hatch": "Remove the suppression marker. Fix the finding that it hid.",
    "test_builds_repo": "Pass repository input in memory.",
    "test_builds_tree": "Keep setup data in memory.",
    "test_fixture_reuse_via_constructor": (
        "Move the setup into a factory method that the test calls."
    ),
    "test_principle_citation": "Add a verbatim quote from the unit testing skill to the test.",
    "test_write_gate": (
        "Delegate this test change to the {writer} agent. To change it here, ask the user to run "
        "`{hint}` or `$adw-config tests allow --for 30m`."
    ),
    "test_writer_definition": "Ask the user to edit the test writer file in a terminal.",
    "three_item_list": "Change the list to two items or to a different sentence structure.",
    "throat_clearing": "Start with the point.",
    "typed_ellipsis": "Use one … character with no extra period.",
    "unconfirmed_directive": (
        "Keep the comment only if a tool reads it. Otherwise, delete the comment."
    ),
    "uniform_paragraph_endings": "End some paragraphs on a long sentence.",
    "unresolved_doc_reference": (
        "Change the reference to a name from this file or to a code span in backticks."
    ),
    "unscannable_file": "Make the file readable UTF-8 text within the scan byte limit.",
    "utilize": "Replace the word with 'use'.",
    "vague_quantity": "Replace the phrase with the number or the names of the items.",
    "version_control_comment": "Move the change history into the commit message.",
    "watcher_install_surface": "Edit the repo source instead of the live install.",
    "watcher_wiring_removal": (
        "Keep the watcher hook entries in this file unchanged. Reinstall the plugin to change the "
        "hook wiring."
    ),
    "weak_sentence_starter": "Lead with the subject or the verb.",
    "weak_why_comment": (
        "Name the concrete constraint or consequence. If none exists, delete the comment."
    ),
    "what_comment": (
        "Rewrite the comment as a reason with a causal word such as because. If no reason exists, "
        "delete the comment."
    ),
    "what_docstring": (
        "Rewrite the docstring as a reason with a causal word such as because. If no reason "
        "exists, delete the docstring."
    ),
    "wordiness": "Replace the phrase with 'to'.",
    "wording_assertion": (
        "Assert the behavior behind the text, for example a rule id or an exit code. Delete a test "
        "that checks only wording."
    ),
    "wording_debt_lock": "Check behavior, not wording, in each assertion that you add or change.",
    "wording_exception_match": "Assert the exception type and its fields instead of its message.",
    "wording_log_assertion": (
        "Assert the log level and the structured fields instead of the message text."
    ),
    "wording_test_gap": "Check this file by hand for wording assertions.",
    "wording_ui_locator": "Find the element by its test id or role instead of its visible text.",
})

VARIANTS: Final[Mapping[str, str]] = MappingProxyType({
    "dead_metaphor:game_changer": "State the concrete effect.",
    "dead_metaphor:navigate": "State what is hard.",
    "dead_metaphor:tapestry": "Name the real parts.",
    "deferred_work_comment:fixme": (
        "Name the defect in the marker, as in FIXME: Guard the cache so a reload no longer crashes."
    ),
    "deferred_work_comment:hack": (
        "Name the removal condition in the marker, as in HACK: Skip the cache check to cut startup "
        "until version 2."
    ),
    "filler:needless_to_say": "Delete the phrase.",
    "inflated_diction:leverage": "Replace the word with 'use' or a plain verb.",
    "prose_comment_block:run": "Move the explanation to a wiki page.",
    "slop_phrase:any": "Replace the phrase with a concrete statement.",
    "test_write_gate:omp": (
        "OMP names no agent on tool calls, so only a timed window opens this gate. Ask the user to "
        "run `{hint}` or `$adw-config tests allow --for 30m`."
    ),
    "watcher_install_surface:write": (
        "Edit the repo source instead of the live install. For an intended live edit, ask the user "
        "to export ADW_ALLOW_PROTECTED_EDIT, which releases every self-protection rule."
    ),
    "watcher_wiring_removal:switch": "Ask the user to make this settings change in a terminal.",
    "wordiness:due_to": "Replace the phrase with 'because'.",
})

NOTICES: Final[Mapping[str, str]] = MappingProxyType({
    "advice_dropped": (
        "agent-discipline-watcher dropped {count} over the size limit for the model. The Stop "
        "review showed the dropped advice when it ran."
    ),
    "advice_lead": "Advice from the last Stop review, not a block.",
    "baseline_lead": (
        "agent-discipline-watcher: this file already carried {count} before this edit. "
        "Keep the work within the requested scope."
    ),
    "batch_blocked": "PostToolBatch blocked the batch. Fix the reported findings.",
    "block_lead": "agent-discipline-watcher blocked these findings:",
    "commit_alias_env": (
        "This command sets git configuration from a shell variable, so the commit gate cannot "
        "resolve git {verb}. Run git commit as its own plain command."
    ),
    "commit_ambiguous_function": (
        "This function has different readable definitions, so the commit gate cannot resolve its "
        "call. Run git commit as its own plain command."
    ),
    "commit_directory_move": (
        "env -C or sudo -D moves the commit into another directory. Run cd in a separate tool call "
        "before the commit."
    ),
    "commit_dynamic_directory": (
        "This command moves into a folder named by a variable or substitution, so the commit gate "
        "cannot tell which repository commits. Run git commit as its own plain command."
    ),
    "commit_dynamic_index": (
        "The commit gate cannot tell which GIT_INDEX_FILE this command uses. Set a literal index "
        "path directly on git commit."
    ),
    "commit_editor_message": (
        "The commit message comes from an editor that the commit gate cannot read. Pass the "
        "message with -m or --file."
    ),
    "commit_folder_missing": (
        "The commit folder {folder} does not exist. Create the folder before the commit."
    ),
    "commit_index_write": (
        "Run the index write in a separate tool call so that the commit gate can scan the final "
        "index."
    ),
    "commit_location_override": (
        "GIT_DIR, GIT_WORK_TREE, GIT_COMMON_DIR, or GIT_OBJECT_DIRECTORY changes the repository, "
        "so the commit gate cannot tell which index it records. Commit without them."
    ),
    "commit_message_ambiguous_home": (
        "The commit message path names both a literal and an expanded home folder. Use an absolute "
        "path."
    ),
    "commit_message_file_missing": (
        "The -F or --file option names no file. Pass a file name after the option."
    ),
    "commit_message_file_unread": (
        "The commit gate cannot read the commit message file {path}. Pass the message with -m or a "
        "readable --file."
    ),
    "commit_message_file_unresolved": (
        "The commit gate cannot resolve the commit message file. Pass a literal path with --file."
    ),
    "commit_message_stdin": (
        "The commit message stdin is not available. Pass the message with -m or a readable --file."
    ),
    "commit_message_unresolved": (
        "The commit gate cannot resolve the commit message. Pass a literal message with -m."
    ),
    "commit_missing_script": (
        "This command runs a script that does not exist yet, and an earlier step that the commit "
        "gate cannot follow may create it. Create the script in a separate tool call first."
    ),
    "commit_named_script": (
        "This command runs a script the commit gate cannot read, and the command or the script "
        "names commit. Run git commit as its own plain command."
    ),
    "commit_not_folder": "The path {folder} is not a folder. Run the commit in an existing folder.",
    "commit_piped_shell": (
        "This command pipes text that names commit into a shell, so the commit gate cannot read "
        "it. Run git commit as its own plain command."
    ),
    "commit_plain": "Run git commit as its own plain command.",
    "commit_refused": "agent-discipline-watcher blocked this commit. Cause: ",
    "commit_relocating_flag": (
        "--git-dir or --work-tree moves the commit to another repository or index. Commit without "
        "them."
    ),
    "commit_runner_input": (
        "This command hands its input to a command runner such as xargs or find -exec, so the "
        "commit gate cannot read the command it runs. Run git commit as its own plain command."
    ),
    "commit_stage_separately": (
        "The commit gate scans the index before the command runs, so it cannot judge content that "
        "this command stages or reads. Stage the files in a separate tool call. Then commit "
        "without paths, -a, -i, -o, or -p."
    ),
    "commit_stale_script": (
        "This command changes a script or its folder and then runs it, so the commit gate would "
        "read the old script. Change the script in a separate tool call first."
    ),
    "commit_too_deep": (
        "This command nests shells or scripts deeper than the commit gate reads. Run git commit as "
        "its own plain command."
    ),
    "commit_too_large": (
        "This command is too large for the commit gate to read in time. Run git commit as its own "
        "plain command."
    ),
    "commit_unread_index": (
        "The commit gate could not read the index of {repo}, which lies outside the current "
        "project. Run the commit in a session for that project."
    ),
    "commit_unread_script": (
        "This command runs a script the commit gate cannot read, so it cannot check for a commit. "
        "Run git commit as its own plain command."
    ),
    "commit_unreadable_quoting": (
        "The commit gate cannot read the quoting in this command, so it cannot see what the commit "
        "records. Run git commit as its own plain command."
    ),
    "commit_unsettled": (
        "This command runs scripts in a loop that the commit gate cannot settle. Run git commit as "
        "its own plain command."
    ),
    "commit_worktree_option": (
        "The commit gate cannot resolve the worktree commit {part}. Run git commit as its own "
        "plain command."
    ),
    "commit_worktree_write": (
        "Run the worktree write in a separate tool call so that the commit gate can read its "
        "content."
    ),
    "config_advice": "Repair the gate config at {path} before you retry.",
    "config_advice_missing": "ADW found no project config. Retry the action.",
    "config_bad_length": (
        "The length of {field} is out of range. Use a value of 1 to {limit} characters."
    ),
    "config_bad_model": (
        "values.adw_model has an invalid value. Use a model name of at most 256 characters."
    ),
    "config_baseline": (
        "values.baseline has an unknown mode. Use git, report or none."
    ),
    "config_boundary_enabled": "data_boundary.enabled is not a JSON boolean. Use true or false.",
    "config_boundary_field": "data_boundary names an unknown field. Use only the enabled field.",
    "config_command_failed": (
        "ADW Lite could not run the config command ({failure}). Retry the corrected config command."
    ),
    "config_control_char": "{field} contains a control character. Remove the control character.",
    "config_delimiters": (
        "The project config has mismatched delimiters. Correct the mismatched delimiters."
    ),
    "config_depth": "The project config nests deeper than the limit. Reduce the config nesting.",
    "config_duplicate_key": "the key {key} appears twice",
    "config_exempt_family": "exempt_families names an unknown family. Use only known family names.",
    "config_failure": (
        "agent-discipline-watcher could not evaluate this {subject} and blocked it. {advice} "
        "Cause: "
    ),
    "config_gate_value": (
        "A family gate has an invalid value. Set each family gate to off, observe or enforce."
    ),
    "config_header": "ADW Lite config at {path}:",
    "config_invalid_json": (
        "The project config is not valid JSON ({error}). Correct the project config JSON."
    ),
    "config_json_constant": "the value {value} is not standard JSON",
    "config_kill_family": (
        "values.kill_switches names an unknown family. Use only known family names."
    ),
    "config_kill_value": "A kill switch is not a JSON boolean. Use true or false.",
    "config_legacy_family": (
        "The legacy family {family} is not a JSON boolean. Set {family} to true or false."
    ),
    "config_locked_rule": "{rule} always blocks. Remove {rule} from the change.",
    "config_no_object": (
        "The project config does not hold a JSON object. Use a JSON object at the config root."
    ),
    "config_no_project": (
        "The config hook got no current project folder. Run the command inside a project."
    ),
    "config_no_rule_gate": "This rule has no editable gate. Choose a rule with an editable gate.",
    "config_non_string_key": "{field} has a key that is not a string. Use string keys only.",
    "config_not_boolean": "{field} is not a JSON boolean. Use true or false.",
    "config_not_file": (
        "The project config is not a regular file. Replace the project config with a regular file."
    ),
    "config_not_list": "{field} is not a list within the size limit. Use a shorter JSON list.",
    "config_not_object": "{field} is not an object. Use a JSON object.",
    "config_not_string": "{field} is not a string. Use a string value.",
    "config_override_language": (
        "language_overrides.{pattern} names no Linguist language. Use a language name from "
        "Linguist."
    ),
    "config_owner_key": "{key} is not an owner key. Use one of the owner keys.",
    "config_prose_argument": "prose-languages has an invalid value. Use en, de, or en,de.",
    "config_prose_list": "prose_languages has an invalid value. List en, de, or both, each once.",
    "config_protected_key": "{key} belongs to the protected policy. Remove {key} from the change.",
    "config_rule_gate_empty": "A rule gate map names no surface. Name at least one surface.",
    "config_rule_gate_surface": "A rule gate names an unknown surface. Use prose, commit or all.",
    "config_rule_gate_value": (
        "A rule gate has an invalid value. Set each rule gate to off, observe, enforce or judged."
    ),
    "config_scratch_root": (
        "The scratch_roots entry {root} names no known home folder. Start the entry with a known "
        "home folder."
    ),
    "config_size": "The project config is larger than the size limit. Remove unused entries.",
    "config_size_reply": "The project config is larger than the size limit. Remove unused entries.",
    "config_tests_policy": "The tests value is invalid. Use allow or deny.",
    "config_tests_window": "A tests window lasts at most eight hours. Use a shorter --for value.",
    "config_threshold": "{key} is out of range. Use an integer from {minimum} through 10000.",
    "config_too_many": "{field} has too many entries. Remove the extra entries.",
    "config_unknown_check_family": (
        "values.checks names an unknown family. Use only known family names."
    ),
    "config_unknown_gate_family": (
        "values.gates names an unknown family. Use only known family names."
    ),
    "config_unknown_key": "{key} is not an editable policy field. Remove {key} from the change.",
    "config_unknown_rule": "values.rule_gates names an unknown rule. Use only known rule names.",
    "config_unreadable": (
        "ADW cannot read the project config ({error}). Make the project config readable."
    ),
    "config_updated": "ADW Lite updated {changes}.",
    "contract": CONTRACT_TEXT,
    "contract_reminder": (
        "ADW Lite is active. Fix each named file and line before you retry the blocked action. "
        "Keep the gate and its state in place."
    ),
    "copies_found": (
        "ADW Lite found another engine copy beside {running}. Check which copy each host "
        "uses.\n{listed}"
    ),
    "copies_header": "Installed ADW copies:",
    "copies_none": "Installed ADW copies: none",
    "data_boundary_reason": (
        "The data boundary blocked a file reference in the prompt. Read the file with the Read "
        "tool."
    ),
    "duplicates_unchecked": (
        "agent-discipline-watcher: Stop reached its time limit before the duplicate content check. "
        "The check runs again at the next Stop."
    ),
    "event_overflow": "ADW Lite could not fit the event in memory. Retry with a smaller tool call.",
    "event_unreadable": "ADW Lite could not read the hook event. Retry the action.",
    "feedback_fallback": "Fix the blocked findings before you retry.",
    "firewall_block": (
        "The agent discipline firewall blocked this prompt for the rules {names}. Rephrase the "
        "prompt without those patterns."
    ),
    "held_state_release": (
        "agent-discipline-watcher: ADW cannot read the state it holds for this session in {path}, "
        "so this Stop skips its checks and lets the turn end."
    ),
    "host_unknown": "ADW Lite does not support --host {value}. Pass --host claude or --host codex.",
    "import_lead": (
        "agent-discipline-watcher found {count} in {files} that you did not write. ADW does not "
        "block on this content. Fix a finding in it only if you now own the content."
    ),
    "inherited_action": "Keep the existing content unless the user asked for a change.",
    "invalid_payload": "ADW cannot read the {event} payload.",
    "journal_damaged": "The session journal holds a damaged overflow state.",
    "journal_full": (
        "The candidate journal is full. Start a new session to recover the omitted files."
    ),
    "journal_truncated": (
        "The session journal dropped entries for {identity}{counts}. Edit the affected file again "
        "with fewer candidates before you retry."
    ),
    "mcp_backoff": (
        "MCP server {server} had {count} and stays in backoff for {remaining}. The call runs. "
        "Check the provider before you rely on its result."
    ),
    "mcp_contract_invalid": (
        "The MCP argument contract mcp_contract.json is missing or invalid. Reinstall the ADW Lite "
        "plugin."
    ),
    "mcp_inspection_limit": (
        "The MCP arguments exceed the inspection limit of {nodes} values or {depth} levels. Pass "
        "fewer or flatter arguments."
    ),
    "mcp_uri_not_local": (
        "The MCP file URI {uri} names no absolute local path. Use a file URI with an absolute "
        "local path."
    ),
    "mcp_uri_percent": (
        "The MCP file URI {uri} has a percent sign without two hex digits. Write each literal "
        "percent sign as %25."
    ),
    "observe_lead": (
        "agent-discipline-watcher reports these findings and does not block. Fix each correct "
        "finding. For each other finding, state why it stands."
    ),
    "opaque_unread": "The inline {name} payload is not a literal that the gate can read.",
    "opaque_writing": (
        "The inline {name} payload can write or run code that the gate cannot follow."
    ),
    "payload_failure": (
        "agent-discipline-watcher could not read the tool call and blocked it. Retry the call "
        "once. Cause: "
    ),
    "python_no_code": (
        "The Python tool input holds no code. Pass the Python source as a non-empty code string."
    ),
    "python_no_input": (
        "The Python tool call holds no tool_input object. Pass the code in tool_input."
    ),
    "python_unproven": (
        "ADW cannot prove that the Python tool call writes nothing. The checker rejected "
        "{rejection}."
    ),
    "queued_header": (
        "agent-discipline-watcher: Stop reached its time limit. ADW tracks the remaining work for "
        "the next Stop."
    ),
    "scope_capped": (
        "agent-discipline-watcher: {dropped} without a pending finding left the Stop rescan, "
        "because one scope tracks at most {limit} files."
    ),
    "seal_notice": (
        "ADW Lite: the project config {path} no longer matches the hash that /adw-light:config "
        "stored when it last wrote the file. The changed file still applies. Ask the user to "
        "confirm the change with /adw-light:config."
    ),
    "special_target": (
        "Write target {path} is not a regular file, so no scan sees the text that reaches its "
        "reader. Write to a regular file instead."
    ),
    "stall_own": (
        "agent-discipline-watcher: the agent left its own findings unfixed through {repeats}, so "
        "ADW stops blocking. Fix these findings: {findings}.{tail}"
    ),
    "stall_repeat": (
        "agent-discipline-watcher: the same Stop block repeated {repeats} with no change, so ADW "
        "stops blocking it.{tail}"
    ),
    "stall_unchanged": (
        "agent-discipline-watcher: {count} in {files} stayed unchanged through {repeats} in a row, "
        "so ADW stops blocking.{tail}"
    ),
    "state_failure": (
        "ADW cannot verify its agent discipline state. Repair the state store before you stop. "
        "Cause: "
    ),
    "state_recovered": (
        "agent-discipline-watcher: ADW could not read the session state file. ADW copied it to "
        "{aside} and restored the last good copy. The changes after that copy are gone."
    ),
    "stop_header_note": (
        "agent-discipline-watcher: only a generated-header phrase marks these files as generated, "
        "so their length findings do not block this Stop. Mark each generated file as "
        "linguist-generated in .gitattributes."
    ),
    "stop_skipped": (
        "agent-discipline-watcher: Stop reached its time limit before it scanned {count} "
        "{noun}{named}{more}. {tracked} tracked for the next Stop."
    ),
    "style_row": (
        "- The user prompt uses {family} patterns ({rules}). Do not copy that style into your "
        "output."
    ),
    "subagent_note_header": (
        "agent-discipline-watcher: these findings belong to subagents. They block only the Stop of "
        "the subagent that owns them, not this Stop."
    ),
    "temp_malformed": (
        "agent-discipline-watcher skipped {count} in the scratch provenance file. ADW counts a "
        "copy of each temp file on a skipped line as imported."
    ),
    "tool_failure": (
        "The tool call failed {count} times{dimension}: {error}. Fix the root cause before you "
        "call the tool again."
    ),
    "upheld_over_bound": (
        "ADW holds more review blocks for this turn than its journal can carry, so the turn stays "
        "blocked. Change the flagged files to release the turn."
    ),
    "upheld_unreadable": (
        "ADW cannot read the review blocks it holds for this turn, so the turn stays blocked. Ask "
        "the user to start a new session if this message returns."
    ),
    "upheld_unverifiable": (
        "ADW cannot read a file that holds a blocked text, so it cannot tell whether the text "
        "changed. Make the file readable to release the review block."
    ),
})

FINDINGS = CountedNoun("finding", "findings")
COUNTED_NOUNS: Final[Mapping[str, Mapping[str, CountedNoun]]] = MappingProxyType({
    "advice_dropped": {"count": CountedNoun("held Stop advice note", "held Stop advice notes")},
    "baseline_lead": {"count": FINDINGS},
    "import_lead": {"count": FINDINGS, "files": CountedNoun("copied file", "copied files")},
    "mcp_backoff": {
        "count": CountedNoun("failure", "failures"),
        "remaining": CountedNoun("more second", "more seconds"),
    },
    "scope_capped": {"dropped": CountedNoun("older edited file", "older edited files")},
    "stall_own": {"repeats": CountedNoun("identical Stop", "identical Stops")},
    "stall_repeat": {"repeats": CountedNoun("time", "times")},
    "stall_unchanged": {"count": FINDINGS, "repeats": CountedNoun("Stop", "Stops")},
    "temp_malformed": {"count": CountedNoun("damaged line", "damaged lines")},
})


def action_text(rule: str, variant: str = "") -> str:
    texts, key = (VARIANTS, f"{rule}:{variant}") if variant else (ACTIONS, rule)
    return texts[key]


def notice_template(name: str) -> str:
    return NOTICES[name]


def counted_fields(name: str, fields: Mapping[str, object]) -> dict[str, object]:
    nouns = COUNTED_NOUNS.get(name, {})
    return {
        key: nouns[key].counted(value) if key in nouns and isinstance(value, int) else value
        for key, value in fields.items()
    }


def notice_text(name: str, **fields: object) -> str:
    return NOTICES[name].format(**counted_fields(name, fields))
