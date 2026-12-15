<p align="center"><img src=".claude-plugin/icon.png" alt="Token Hunter icon" width="128"></p>

<h1 align="center">Token Hunter</h1>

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

In Claude Code (2.1.275 or later):

```
/plugin install token-hunter --marketplace vbanurag/token-hunter
```

Or in two steps, or from a shell:

```sh
/plugin marketplace add vbanurag/token-hunter
/plugin install token-hunter@token-hunter

claude plugin marketplace add vbanurag/token-hunter && claude plugin install token-hunter@token-hunter
```

Enabled by default: that one install turns on everything, with no settings to edit: the `token-hunter` skill, the `token-observer` agent and both hooks. Start a new session (or run `/reload-plugins`) to load them. To turn it off: `claude plugin disable token-hunter@token-hunter`; to remove it: `claude plugin uninstall token-hunter@token-hunter`.

The hooks:

- `read` blocks a Read without offset/limit on a file of `TOKEN_HUNTER_READ_KB` or more (default 64 KB, about 16k tokens), once per file per session. A retry passes.
- `model`: when you're on Opus or Sonnet and a prompt looks light (keywords like rename, typo, list, explain, summarise, commit; or a short request with no heavy words like design, debug, refactor), adds a note asking Claude to recommend a lighter model before starting. Other prompts get nothing. At most once every `TOKEN_HUNTER_MODEL_COOLDOWN` prompts (default 10). If the model is unknown, one general check on the first prompt.

To hack on it locally, clone into `~/.claude/skills/token-hunter`: Claude Code loads it as `token-hunter@skills-dir`.

## Use

The full command list is in [COMMANDS.md](COMMANDS.md). The most common ones:

```sh
H=$(ls -d ~/.claude/skills/token-hunter/scripts/hunt.py ~/.claude/plugins/cache/*/token-hunter/*/scripts/hunt.py 2>/dev/null | tail -1)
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
.claude-plugin/          plugin + marketplace manifests
hooks/hooks.json         plugin hooks (read guard, model check)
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

## License

MIT, see [LICENSE](LICENSE).
