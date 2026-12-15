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
| Model check | On Opus or Sonnet, a light prompt gets a suggestion to switch to a lighter model before Claude starts ([how it works](#model-check)); also available on its own as the `model-check` plugin |
| Token profiler | `hunt.py profile` attributes usage to each prompt, tool, subagent and model |
| Observer agent | `token-observer` (Haiku, read-only) profiles a session and flags unnecessary context retrieval |
| Pre-tool hook | Blocks the first whole-file Read of a large file in a session; a retry passes |
| Compression check | `hunt.py compress-check` lists the code, paths, flags, numbers and MUST/NEVER rules a shorter prompt lost |
| Benchmarks | `hunt.py bench` compares variants on tokens or cost against task success |
| Dashboard | Project-wise HTML page: every project's tokens, cost, cache hit, sessions, heaviest prompts, tools and findings. Open it from the band's **Dashboard** button or `hunt.py projects --open` ([details](#dashboard)) |
| Live band | A row above the prompt: model, context fill, cache hit, cost so far, session tokens and the last turn ([details](#live-band)) |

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

Enabled by default: that one install turns on everything, with no settings to edit: the `token-hunter` skill, the `token-observer` agent and its hooks (read guard, model check). Start a new session (or run `/reload-plugins`) to load them. To turn it off: `claude plugin disable token-hunter@token-hunter`; to remove it: `claude plugin uninstall token-hunter@token-hunter`.

The read guard blocks a Read without offset/limit on a file of `TOKEN_HUNTER_READ_KB` or more (default 64 KB, about 16k tokens), once per file per session. A retry passes.

### Just the model check

Want only the model nudge, without the rest of token-hunter? Install the `model-check` plugin from the same marketplace:

```
/plugin install model-check --marketplace vbanurag/token-hunter
```

token-hunter already includes it, so install one or the other: with both, light prompts get the note twice.

To hack on it locally, clone to `~/Desktop/project/token-hunter` and run a session against your checkout, with the installed copy turned off so hooks don't fire twice:

```sh
git clone git@github.com:vbanurag/token-hunter.git ~/Desktop/project/token-hunter
claude plugin disable token-hunter@token-hunter
claude --plugin-dir ~/Desktop/project/token-hunter
claude plugin enable token-hunter@token-hunter   # when done
```

Don't clone into `~/.claude/skills/`: Claude Code would load it as a second plugin (`token-hunter@skills-dir`).

## Live band

After the first turn, token-hunter draws one row above the prompt, so you see spend as it happens:

![The live band above the prompt](docs/band.png)

<sub>Rendering of the band row with demo numbers (the text is the band's exact output from its test).</sub>

As text:

```
◎ token-hunter · opus · ctx 42% · cache 91% · ~$1.23 · 512.4k tokens · last 82.0k in / 1.2k out, 12s   [Hide]
```

| Part | Meaning |
|---|---|
| `opus` | the model you're on now |
| `ctx 42%` | how full the context window is |
| `cache 91%` | share of input tokens served from the prompt cache this session (higher is cheaper) |
| `~$1.23` | Claude Code's own cost estimate for the session, the `/cost` figure (not a bill) |
| `512.4k tokens` | all tokens this session (input, cache writes, cache reads, output), subagents included |
| `last … in / … out, 12s` | the last main turn: everything it sent, what it wrote, how long it took |

At 80% context the row adds `context 85% full: /compact?`. **Dashboard** builds the [project-wise dashboard](#dashboard) and opens it in your browser, with the current project first. **Hide** removes the row for the rest of the session. The band reads only what Claude Code reports to plugins: no files, no network.

## Dashboard

One page for all your Claude Code projects, built from the session logs in `~/.claude/projects/`:

![Project-wise dashboard](docs/projects.png)

<sub>Demo data from `docs/make_demo.py`.</sub>

- **Overview:** projects, sessions, total tokens, cache hit and cost across everything, then one bar per project (click it to jump there).
- **Per project:** the same cards per project: token mix, sessions (most recent first), heaviest prompts, tools by carry, findings, and every table under "All data".
- **Cost:** Claude Code's own `/cost` estimate from each session log. Pass `--rates INPUT,CACHE_WRITE,CACHE_READ,OUTPUT` to price it yourself instead.
- **How to fix:** under Findings, one block per problem found (largest saving first): why it costs tokens, numbered steps, a before/after example, and ready-made CLAUDE.md rules with a Copy button. The overview has the same for all projects combined.
- **Cost per day:** a column chart for all projects and for each project. Hover a day for its cost. Without `--rates` it spreads each session's Claude Code total evenly over that session's API calls (approximate, labelled on the chart); with `--rates` each call is priced on the day it ran (exact).

Open it either way:

- the **Dashboard** button on the [band](#live-band), or
- `python3 scripts/hunt.py projects --open` (flags: `--days 30` for the window, `0` = all time; `--focus <dir>` for the project shown first, default the current directory; `--out` for the file, default `~/.claude/token-hunter/dashboard.html`).

For a single session there is still `python3 scripts/hunt.py dashboard FILE.jsonl --out page.html --open`.

## Model check

Claude Code can't switch its own model, and a big model on a small job wastes tokens. The model check closes that gap with two hooks and one question, and costs nothing on prompts where it stays quiet.

```
your prompt ──▶ UserPromptSubmit hook ──▶ light prompt on a heavy model? ──no──▶ nothing added (0 tokens)
                                                  │ yes
                                                  ▼
                         ~100-token note ──▶ Claude asks before starting:
                                             ● Haiku (Recommended)
                                             ○ Continue on Opus
                                                  │
                                       you type /model haiku (or continue)
```

**1. Which model are you on?** The hook reads the model of Claude's latest reply from the session log. Before the first reply it uses the model the `SessionStart` hook saved, if Claude Code sent one.

**2. Is the prompt light?** Heavy words always win, so those prompts are never flagged.

| Signal | Examples |
|---|---|
| Light words | rename, typo, format, lint, list, show, what is, where is, explain, summarise, find, grep, look up, count, comment, docstring, bump, version, commit, push, status, translate, readme |
| Heavy words (block the nudge) | design, architect, refactor, debug, root cause, RCA, migrate, security, performance, optimise, implement, build, plan, investigate, why, race, deadlock, concurrency, audit |
| Short request | 12 words or fewer, with no heavy word |

**3. What does it suggest?**

| You're on | Prompt | Suggestion |
|---|---|---|
| Opus | has a light word | Haiku |
| Opus | short, no light word | Sonnet |
| Sonnet | has a light word | Haiku |
| Haiku, or any heavy prompt, or a `/command` | — | nothing |
| Unknown model | first prompt only | a general "prefer the lightest model that fits" check |

**4. Claude decides and asks.** The note tells Claude to prefer the lightest model that can do the job well. If the suggested model can, Claude asks you before starting; if the task really needs the current model, it goes ahead without asking. You switch with `/model haiku` or `/model sonnet`.

**5. No nagging.** After a suggestion, the next `TOKEN_HUNTER_MODEL_COOLDOWN` prompts (default 10) get nothing, so declining once doesn't mean being asked again on every prompt.

```sh
TOKEN_HUNTER_MODEL_COOLDOWN=5 claude   # suggest at most every 5 prompts
```

**Limits.** It matches words, not meaning: "list all race conditions" stays quiet because "race" counts as heavy. After you run `/model`, the hook sees the new model only once Claude has replied. It never switches the model itself and never blocks a prompt.

## Use

The full command list is in [COMMANDS.md](COMMANDS.md). Run these from your clone of this repo, so the script is always the one you checked out. The installed plugin's copy is at `~/.claude/plugins/cache/token-hunter/token-hunter/<version>/scripts/hunt.py` (`claude plugin list` shows the version); use that exact path, not a wildcard. The most common ones:

```sh
cd ~/Desktop/project/token-hunter          # your clone
S=~/.claude/projects/<your-path-with-slashes-as-dashes>

python3 scripts/hunt.py scan . --top 10
python3 scripts/hunt.py profile "$(ls -t $S/*.jsonl | head -1)" --top 8
python3 scripts/hunt.py projects --open                      # project-wise dashboard (last 30 days)
python3 scripts/hunt.py dashboard "$(ls -t $S/*.jsonl | head -1)" --out ~/token-hunter.html --open   # one session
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
scripts/hunt.py          scan, usage, profile, compress-check, bench, dashboard, projects
scripts/guard.py         read-guard hook
plugins/model-check/     standalone model-check plugin (also used by token-hunter's hooks)
agents/token-observer.md observer subagent
.claude-plugin/          plugin + marketplace manifests
hooks/hooks.json         plugin hooks (read guard, model check) + band module
hooks/band/              live band (register.tsx) and its test
types/index.d.ts         band state contract
references/playbook.md   deeper audits and benchmark method
docs/                    demo generator, demo session, dashboard and screenshots
tests/                   pytest suite
```

## Test

```sh
python3 -m pytest -q tests
claude plugin test .        # band tests, run by the engine
python3 docs/make_demo.py   # rebuild demo dashboard and profile
```

## Privacy

Session logs contain your prompts and tool output. The dashboards include prompt snippets, so keep them local unless you mean to share them. `projects` (and the band's Dashboard button) reads every session log under `~/.claude/projects/` from the chosen window; the other commands read only the files you pass them. Nothing leaves your machine.

## License

MIT, see [LICENSE](LICENSE).
