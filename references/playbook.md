# Token Hunter playbook

Read only for deeper audits. Each item: symptom → fix → how to measure.

## Always-loaded instructions
- CLAUDE.md / AGENTS.md / rules over ~2k est. tokens → move rarely-needed sections into referenced files or skills loaded on demand. Measure: `hunt.py scan` instruction_est_tokens before/after.
- Duplicate rules across CLAUDE.md, rules, and skills → keep one source, link the others.
- Skill descriptions are always in context; bodies load on use. Keep descriptions to trigger words, push detail into the body or `references/`.

## Tool schemas and MCP
- Many connected MCP servers inflate every request. Suggest disabling unused servers per project (user decides; never change settings silently). Measure: user's `/context` tool-schema line.

## Reads and outputs
- Full-file reads of large files → grep/symbol search, then bounded ranges.
- Verbose commands (test runners, installs, builds) → quiet flags, `| tail -n 50`, `grep -E 'FAIL|Error'`; always keep exit status and failure output.
- Repeated reads of unchanged files → reuse what is already in context.
- Huge JSON/log dumps → `jq` projections, `head`, counts.

## Session hygiene
- Long sessions with stale history → suggest `/compact` with a focus, or a fresh session with a handoff (decisions, paths, open work, test results). Only with permission.
- Cache: stable prefixes (instructions, tool list) get cache reads; frequent edits to always-loaded files cause cache writes. Compare cache_read vs cache_creation in `hunt.py usage`.

## Agents
- Subagents cost their own context plus summaries; use for genuinely parallel or context-isolating work, not as a token trick.

## Reading `profile` output
- `tokens` = provider usage of the main agent; `subagent_tokens` separate; `all_tokens` = both.
- `carry_est_tokens` = a tool result's est. size x the API calls that came after it. Big results early in long sessions are the most expensive. Compaction is not modelled, so carry over-counts in compacted sessions.
- `repeated_command` ignores edits made through Bash (`sed -i`), so a rerun after one is a false positive: check before reporting.

## Regression benchmarks
1. Pick 3-10 representative tasks with a checkable success criterion (tests pass, expected file content).
2. Run each task per variant in a fresh headless session, e.g. `claude -p "<task>" --model sonnet --output-format json` (the JSON gives `session_id`; the log is `~/.claude/projects/<project>/<session_id>.jsonl`).
3. Record `task,variant,jsonl,success` rows in `runs.csv` (paths relative to the CSV).
4. `python3 scripts/hunt.py bench runs.csv --baseline <variant> [--rates ...]`. It compares only tasks every variant ran. A cheaper variant with a lower success rate is a regression, not a saving: report both numbers.
Headless runs cost real tokens. Confirm the plan and run count with the user first.

## Compress mode checklist
- Keep: every constraint, MUST/NEVER rule, path, command, number, example that disambiguates.
- Drop: restatements, filler, motivational prose, examples that repeat a rule.
- Show before/after est. tokens with the same counting method.
