import { expect, test } from 'claude-code/testing'

const BAND = {
  plugin: 'token-hunter',
  component: 'AbovePrompt',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 3,
    bodyColumns: 160,
    scroll: { offset: 0, bodyRows: 3 },
    view: {},
  },
} as const

const usage = (i: number, cw: number, cr: number, o: number) => ({
  input_tokens: i,
  cache_creation_input_tokens: cw,
  cache_read_input_tokens: cr,
  output_tokens: o,
  model: 'claude-opus-5-5',
})

const turn = (turnId: string, u: ReturnType<typeof usage>, agentId?: string) => ({
  turnId,
  answer: 'done',
  durationMs: 12_400,
  isAborted: false,
  reason: 'answer' as const,
  text: 'done',
  usage: u,
  ...(agentId ? { agentId } : {}),
})

test('the band sums turns and shows the last main turn, on every surface', async ($, on) => {
  on('session.model', () => ({ value: 'claude-opus-5-5' }))
  on('session.usage', () => ({
    value: { startedAt: 0, context: { window: 200_000, tokens: 170_000, percent: 85 }, rateLimits: [], cost: { usd: 1.234 } },
  }))
  on('turn.complete', (_, e) => ({ text: e.answer }))

  await $.turn.complete(turn('t1', usage(10, 20_000, 0, 500)))
  await $.turn.complete(turn('t2', usage(5, 1_000, 60_000, 300), 'sub1'))
  await $.turn.complete(turn('t3', usage(5, 2_000, 80_000, 1_200)))

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const row = await ui.find({ type: 'Text', text: /token-hunter/ })
    // cache hit = 140k read / (20 input + 23k write + 140k read) = 86%
    expect(row?.text).toBe('◎ token-hunter · opus · ctx 85% · cache 86% · ~$1.23 · 165.0k tokens · last 82.0k in / 1.2k out, 12s ')
    expect((await ui.find({ type: 'Text', text: /compact/ }))?.text).toBe('context 85% full: /compact? ')
    await ui.unmount()
  }
})

test('Dashboard builds the project-wise page with hunt.py and says where it is', async ($, on) => {
  const runs: (readonly string[])[] = []
  const toasts: string[] = []
  on('session.model', () => ({ value: 'claude-opus-5-5' }))
  on('session.usage', () => ({ value: { startedAt: 0, context: { window: 200_000, tokens: 1_000, percent: 1 }, rateLimits: [] } }))
  on('process.run', (_, e) => {
    runs.push(e.argv)
    return { value: { exitCode: 0, stdout: '{"written": "/h/.claude/token-hunter/dashboard.html", "projects": 3}\n', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('ui.toast', (_, e) => {
    toasts.push(e.text)
    return { value: undefined }
  })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'dashboard' })
  expect(runs.length).toBe(1)
  const argv = runs[0] ?? []
  expect(argv[0]).toBe('python3')
  expect((argv[1] ?? '').endsWith('/scripts/hunt.py')).toBe(true)
  expect(argv.slice(2)).toEqual(['projects', '--open'])
  expect(toasts.at(-1)).toBe('token-hunter: dashboard opened (/h/.claude/token-hunter/dashboard.html)')
  await ui.unmount()
})

test('a failing dashboard build says why', async ($, on) => {
  const toasts: string[] = []
  on('session.model', () => ({ value: 'claude-opus-5-5' }))
  on('session.usage', () => ({ value: { startedAt: 0, context: { window: 200_000, tokens: 1_000, percent: 1 }, rateLimits: [] } }))
  on('process.run', () => ({ value: { exitCode: 1, stdout: '', stderr: 'Traceback\nPermissionError: denied\n', isStdoutTruncated: false, isStderrTruncated: false } }))
  on('ui.toast', (_, e) => {
    toasts.push(e.text)
    return { value: undefined }
  })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'dashboard' })
  expect(toasts.at(-1)).toBe('token-hunter: dashboard failed: PermissionError: denied')
  await ui.unmount()
})

test('loaded mid-session, the band shows context and cost before its first turn', async ($, on) => {
  on('session.model', () => ({ value: 'claude-opus-5-5' }))
  on('session.usage', () => ({
    value: { startedAt: 0, context: { window: 200_000, tokens: 40_000, percent: 20 }, rateLimits: [], cost: { usd: 0.5 } },
  }))

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /token-hunter/ }))?.text).toBe('◎ token-hunter · opus · ctx 20% · ~$0.50 ')
  await ui.unmount()
})

test('the band stays out of the way before the first turn and after Hide', async ($, on) => {
  on('session.model', () => ({ value: 'claude-sonnet-5-5' }))
  on('session.usage', () => ({ value: { startedAt: 0, context: { window: 200_000 }, rateLimits: [] } }))
  on('turn.complete', (_, e) => ({ text: e.answer }))

  let ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /token-hunter/ })).toBe(undefined)
  await ui.unmount()

  await $.turn.complete(turn('t1', usage(10, 100, 900, 50)))
  ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /token-hunter/ }))?.text).toBe(
    '◎ token-hunter · sonnet · cache 89% · 1.1k tokens · last 1.0k in / 50 out, 12s ',
  )
  await ui.press({ key: 'hide' })
  expect(await ui.find({ type: 'Text', text: /token-hunter/ })).toBe(undefined)
  await ui.unmount()
})

test('the band stacks above the bands beneath it, and they stay when it has nothing to show', async ($, on) => {
  let tokens = 0 // no context yet: the row stays silent
  on('session.model', () => ({ value: 'claude-opus-5-5' }))
  on('session.usage', () => ({ value: { startedAt: 0, context: { window: 200_000, tokens }, rateLimits: [] } }))
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)
    return <Text>ponytail band</Text>
  })

  let ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /token-hunter/ })).toBe(undefined)
  expect(await ui.find({ type: 'Text', text: /ponytail band/ })).toBeTruthy()
  await ui.unmount()

  // With figures, the row and the band beneath are both rendered.
  tokens = 1_000
  ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /token-hunter/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /ponytail band/ })).toBeTruthy()
  await ui.unmount()
})
