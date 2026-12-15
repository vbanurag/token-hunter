# Token Hunter

A Claude Code skill that finds and cuts wasted tokens: oversized instructions, unfiltered tool output, repeated reads, heavy subagents and the wrong model for the task. It changes context and output, never correctness. Everything runs locally with the Python standard library: no network, no dependencies.

![Dashboard](docs/dashboard.png)

<details><summary>Dark mode and CLI output</summary>

![Dashboard, dark](docs/dashboard-dark.png)
![profile and hook output](docs/cli.png)

</details>

The screenshots come from a synthetic demo session (`docs/make_demo.py`). Demo cost uses illustrative rates, not real pricing.

## What it does

| Feature | How |
|---|---|
| Audit | `/token-hunter audit .` ranks the top 3-5 waste sources with evidence, a fix and how to measure it |
| Lean mode | `/token-hunter lean <task>` does the task with bounded reads and filtered output |
| Model check | Before a multi-step task, Claude says whether Haiku, Sonnet or Opus fits and asks you to switch with `/model` |
| Token profiler | `hunt.py profile` attributes usage to each prompt, tool, subagent and model |
| Observer agent | `token-observer` (Haiku, read-only) profiles a session and flags unnecessary context retrieval |
| Pre-tool hook | Blocks the first whole-file Read of a large file in a session; a retry passes |
| Compression check | `hunt.py compress-check` lists the code, paths, flags, numbers and MUST/NEVER rules a shorter prompt lost |
| Benchmarks | `hunt.py bench` compares variants on tokens or cost against task success |
| Dashboard | `hunt.py dashboard` writes a static HTML page: tokens, cache hit ratio, latency, cost per task, findings |

## Install

```sh
git clone <this repo> ~/.claude/skills/token-hunter
cp ~/.claude/skills/token-hunter/agents/token-observer.md ~/.claude/agents/   # optional observer agent
```

Optional hooks: add them to `~/.claude/settings.json`, next to any hooks you already have.

```json
"hooks": {
  "PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": "python3 ~/.claude/skills/token-hunter/scripts/guard.py read", "timeout": 5}]}],
  "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/token-hunter/scripts/guard.py model", "timeout": 5}]}]
}
```

- `read` blocks a Read without offset/limit on a file of `TOKEN_HUNTER_READ_KB` or more (default 64 KB, about 16k tokens), once per file per session.
- `model` adds the model check (about 100 tokens) to the first prompt of each session.

## Use

The full command list is in [COMMANDS.md](COMMANDS.md). The most common ones:

```sh
H=~/.claude/skills/token-hunter/scripts/hunt.py
S=~/.claude/projects/<your-path-with-slashes-as-dashes>

python3 $H scan . --top 10
python3 $H profile "$(ls -t $S/*.jsonl | head -1)" --top 8
python3 $H dashboard $(ls -t $S/*.jsonl | head -5) --out ~/token-hunter.html && open ~/token-hunter.html
```

Add `--rates INPUT,CACHE_WRITE,CACHE_READ,OUTPUT` (USD per million tokens, your own prices) to see cost.

## How to read the numbers

- **Usage** (`tokens`, `all_tokens`) is what the provider recorded in the session log, with duplicate records of one message counted once. It is not an invoice.
- **`*_est_tokens`** are estimates: UTF-8 bytes / 4.
- **`carry_est_tokens`** = a tool result's size × the API calls that came after it. A large result early in a long session costs most, because it is sent again with every later call.
- **Known limits:**
  - Compaction is not modelled, so carry over-counts in compacted sessions.
  - Bash reruns after an edit made through Bash (such as `sed -i`) are flagged as repeats.
  - Image tool results count as 0.

## Layout

```
SKILL.md                 skill instructions (modes, model check, rules)
COMMANDS.md              cheat sheet
scripts/hunt.py          scan, usage, profile, compress-check, bench, dashboard
scripts/guard.py         read and model hooks
agents/token-observer.md observer subagent
references/playbook.md   deeper audits and benchmark method
docs/                    demo generator, demo session, dashboard and screenshots
tests/                   pytest suite
```

## Test

```sh
python3 -m pytest -q tests
python3 docs/make_demo.py   # rebuild demo dashboard and profile
```

## Privacy

Session logs contain your prompts and tool output. The dashboard includes prompt snippets, so keep it local unless you mean to share it. The scripts only read the files you pass them.
