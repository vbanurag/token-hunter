import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { LastTurn, Totals } from '../../types'

const ZERO: Totals = { input: 0, cacheWrite: 0, cacheRead: 0, output: 0, turns: 0 }
const totals = atom({ plugin: 'token-hunter', key: 'totals' } as const, ZERO)
const last = atom({ plugin: 'token-hunter', key: 'last' } as const, null as LastTurn | null)
const isHidden = atom({ plugin: 'token-hunter', key: 'isHidden' } as const, false)

const CONTEXT_WARN = 80 // percent of the window; past it, suggest /compact

const compact = (n: number): string =>
  n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : `${Math.round(n)}`

const tier = (model: string): string => (model.match(/haiku|sonnet|opus|fable/i)?.[0] ?? model).toLowerCase()

const cacheHit = (t: Totals): number | null => {
  const all = t.input + t.cacheWrite + t.cacheRead
  return all ? Math.round((100 * t.cacheRead) / all) : null
}

// Builds the project-wise dashboard from the session logs and opens it in the browser;
// the session's own directory is the project shown first.
const openDashboard = async ($: EngineInterface): Promise<void> => {
  $.ui.toast('token-hunter: building the dashboard…')
  const r = await $.process.run(['python3', `${$.plugin.root}/scripts/hunt.py`, 'projects', '--open'], {
    timeoutMs: 180_000,
  })
  if (r.exitCode !== 0) {
    const why = r.stderr.trim().split('\n').pop() || `exit ${r.exitCode}`
    $.ui.toast(`token-hunter: dashboard failed: ${why}`)
    return
  }
  let where = ''
  try {
    where = JSON.parse(r.stdout).written ?? ''
  } catch {
    // stdout was not the JSON line hunt.py prints; the page may still have opened
  }
  $.ui.toast(`token-hunter: dashboard opened${where ? ` (${where})` : ''}`)
}

export const register: Register = on => {
  on('turn.complete', async ($, e, next) => {
    const u = e.usage
    if (u) {
      await update($, totals, t => ({
        input: t.input + u.input_tokens,
        cacheWrite: t.cacheWrite + u.cache_creation_input_tokens,
        cacheRead: t.cacheRead + u.cache_read_input_tokens,
        output: t.output + u.output_tokens,
        turns: t.turns + 1,
      }))
      if (!e.agentId) {
        const turn: LastTurn = {
          input: u.input_tokens + u.cache_creation_input_tokens + u.cache_read_input_tokens,
          output: u.output_tokens,
          seconds: Math.round(e.durationMs / 1000),
        }
        await update($, last, () => turn)
      }
    }
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    // Other plugins' bands come from next(e); this row sits above them, as dev-journal's does.
    const below = await next(e)
    if (e.props.hasSurvey || (await read($, isHidden))) {
      return below
    }
    const [t, turn, usage, model] = await Promise.all([
      read($, totals),
      read($, last),
      $.session.usage(),
      $.session.model(),
    ])
    // Totals count only turns since the band loaded; a session already under way still has context and cost.
    if (t.turns === 0 && !usage.context.tokens) {
      return below
    }
    const hit = cacheHit(t)
    const ctx = usage.context.percent
    const parts = [
      tier(model),
      ctx === undefined ? null : `ctx ${Math.round(ctx)}%`,
      hit === null ? null : `cache ${hit}%`,
      usage.cost ? `~$${usage.cost.usd.toFixed(2)}` : null,
      t.turns ? `${compact(t.input + t.cacheWrite + t.cacheRead + t.output)} tokens` : null,
      turn ? `last ${compact(turn.input)} in / ${compact(turn.output)} out, ${turn.seconds}s` : null,
    ].filter(Boolean)
    const { Box, Button, Text } = $.ui.resolve(e)

    return (
      <Box flexDirection="column">
        <Box>
          <Text dimColor>◎ token-hunter · {parts.join(' · ')} </Text>
          {ctx !== undefined && ctx >= CONTEXT_WARN ? <Text bold>context {Math.round(ctx)}% full: /compact? </Text> : null}
          <Button key="dashboard" label="Dashboard" onPress={() => openDashboard($)} />
          <Button key="hide" label="Hide" onPress={() => update($, isHidden, () => true)} />
        </Box>
        {below}
      </Box>
    )
  })
}
