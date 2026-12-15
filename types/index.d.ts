/** Session token totals the band adds up from every turn (subagents included). */
export type Totals = { input: number; cacheWrite: number; cacheRead: number; output: number; turns: number }
/** The last main-loop turn: all input it sent (cached or not), its output, its time. */
export type LastTurn = { input: number; output: number; seconds: number }

declare module 'claude-code' {
  interface PluginState {
    'token-hunter': { totals: Totals; last: LastTurn | null; isHidden: boolean }
  }
}
