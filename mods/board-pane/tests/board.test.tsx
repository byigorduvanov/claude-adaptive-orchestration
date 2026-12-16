import { expect, mock, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

const PANE = {
  plugin: 'board-pane',
  component: 'Pane',
  requestId: 'board',
  props: {
    title: 'Дошка',
    isFocused: false,
    bodyColumns: 48,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 40 },
    view: {},
  },
} as const
type PaneProps = {
  bodyColumns?: number
  placement?: 'dock' | 'inline' | 'widget' | 'full'
  isFocused?: boolean
}
const pane = (surface: 'terminal' | 'desktop', p: PaneProps = {}) => ({
  ...PANE,
  surface,
  props: { ...PANE.props, ...p },
})

// 19:00 Bangkok; the sample's stamps are minutes before it
const NOW = Date.parse('2026-12-15T19:00:00+07:00')
const at = (hhmm: string) => `2026-12-15T${hhmm}:00+07:00`

const EMPTY = {
  waiting: [],
  briefs: [],
  auto_closed: [],
  work: [],
  goals: [],
  goals_waiting: [],
  stalled: [],
  events: [],
}

// The plan's sample: trading "Симулятор" (one done, two working, one silent 41 min), shop "Оплата"
// (two briefs, one pending), one question taker/maker, two auto-closed, goal video-100 50/100.
const SAMPLE = {
  waiting: [
    {
      id: 'Q1',
      ts: at('18:55'),
      task: 'sim',
      chunk: 'load',
      question: 'Який тип ордерів моделювати?',
      context: 'Від цього залежить, чи результат можна порівняти з живими угодами',
      options: ['maker', 'taker'],
      recommended: 'taker',
      why: 'як у живій торгівлі',
      gate: true,
    },
  ],
  briefs: [
    { task: 'pay', chunk: 'api', subject: 'Платіжний API' },
    { task: 'pay', chunk: 'ui', subject: 'Екран оплати' },
  ],
  auto_closed: [
    { id: 'Q2', task: 'sim', chunk: 'core', question: 'Якою мовою писати ядро?', options: ['Go', 'Rust'], answer: 'Go', why: 'як у trading-core' },
    { id: 'Q3', task: 'sim', chunk: 'core', question: 'Крок часу?', options: ['1 мс', '10 мс'], answer: '1 мс', why: 'точніше' },
  ],
  work: [
    { task: 'sim', chunk: 'research', subject: 'Дослідження', status: 'done', owner: 'a', updated: at('17:00') },
    { task: 'sim', chunk: 'core', subject: 'Ядро симулятора', status: 'in_progress', owner: 'b', updated: at('18:51') },
    { task: 'sim', chunk: 'load', subject: 'Завантаження даних', status: 'in_progress', owner: 'c', updated: at('18:50') },
    { task: 'sim', chunk: 'match', subject: 'Звірка з угодами', status: 'in_progress', owner: 'd', updated: at('18:19') },
    { task: 'pay', chunk: 'api', subject: 'Платіжний API', status: 'briefed', owner: null, updated: at('18:48') },
    { task: 'pay', chunk: 'ui', subject: 'Екран оплати', status: 'briefed', owner: null, updated: at('18:50') },
    { task: 'pay', chunk: 'tests', subject: 'Тести', status: 'pending', owner: null, updated: at('18:40') },
  ],
  goals: [
    { slug: 'video-100', folder: '/Users/x/work/trading', status: 'running', stage: '2/4', progress: '50/100', cadence: 'nightly', updated: '2026-12-15 01:00' },
  ],
  goals_waiting: [],
  stalled: [{ task: 'sim', chunk: 'match', owner: 'd' }],
  events: [
    { ts: at('18:55'), task: 'sim', kind: 'ask', text: 'Q1 waiting-owner (load): Який тип ордерів моделювати?' },
    { ts: at('18:51'), task: 'sim', kind: 'status', text: 'chunk core → in_progress' },
    { ts: '2026-12-14T23:10:00+07:00', task: 'sim', kind: 'brief', text: 'brief for chunk core written' },
  ],
}
const SAMPLE_TASKS = [
  { slug: 'sim', title: 'Симулятор', folder: '/Users/x/work/trading', status: 'open' },
  { slug: 'pay', title: 'Оплата', folder: '/Users/x/work/shop', status: 'open' },
]

type Seed = { digest: unknown; tasks?: unknown } | string | { exitCode: number; stderr: string }

// The engine under the plugin: the board command answers from `seed`, the prompt box records fills.
function engine(on: Parameters<TestBody>[1], seed: { current: Seed }, opens: unknown[] = [], argvs: string[][] = []) {
  const filled: string[] = []
  on('command.register', () => ({ value: { command: 'board' } }))
  on('ui.open', (_, e) => {
    opens.push(e)
    return { value: { isPlaced: true } }
  })
  on('ui.panes', () => ({ value: [] }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', (_, e) => {
    argvs.push([...e.argv])
    const s = seed.current
    if (typeof s === 'object' && 'exitCode' in s) {
      return { value: { exitCode: s.exitCode, stdout: '', stderr: s.stderr, isStdoutTruncated: false, isStderrTruncated: false } }
    }
    const out = typeof s === 'string' ? s : JSON.stringify(e.argv.includes('digest') ? s.digest : (s.tasks ?? []))
    return {
      value: { exitCode: 0, stdout: out, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
    }
  })
  on('prompt.read', () => ({ value: { text: '', cursor: 0 } }))
  on('prompt.fill', (_, e) => {
    filled.push(e.text)

    return { isFilled: true, text: e.text, cursor: e.text.length }
  })
  return filled
}

// The spacing scale the module declares (SCALE in hooks/register.tsx): desktop roomy, terminal tight.
const SP = {
  desktop: { GAP: 2, PAD_X: 2, PAD_Y: 1, ROW: 1, BAR_H: 1 },
  terminal: { GAP: 1, PAD_X: 1, PAD_Y: 0, ROW: 0, BAR_H: 1 },
} as const

const texts = async (ui: { findAll: (q: { type: string }) => Promise<{ text: string }[]> }) =>
  (await ui.findAll({ type: 'Text' })).map(t => t.text)

test('empty board: one card, the example button fills the prompt, no group headings', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  const filled = engine(on, { current: { digest: EMPTY, tasks: [] } })

  await $.session.start({ cwd: '/Users/x/work/Claude-AI', surface: 'desktop', isInteractive: true })
  await clock.advance(0)

  for (const surface of ['terminal', 'desktop'] as const) {
    for (const p of [{}, { placement: 'full' as const, bodyColumns: 140 }]) {
      const ui = await $.ui.mount(pane(surface, p))
      expect(await ui.find({ type: 'Text', text: '✓ Усе спокійно: задач немає' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: /Тут з'являться питання до тебе/ })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: 'Напиши задачу в чат і назви папку: web, shop або іншу.' })).toBeDefined()
      for (const title of [/^Чекає на тебе/, /^Робота по папках$/, /^Довгі цілі$/, /^нічого$/]) {
        expect(await ui.find({ type: 'Text', text: title })).toBeUndefined()
      }
      expect(await ui.findAll({ type: 'Button' })).toHaveLength(1)
      await ui.unmount()
    }
  }

  const ui = await $.ui.mount(pane('desktop'))
  await ui.press({ key: 'example' })
  expect(filled).toHaveLength(1)
  expect(filled[0]).toMatch(/^Задача для trading: /)
  await ui.unmount()
})

test('wide board: verdict, four counters, waiting cards by age, lanes with bars and state words', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  const filled = engine(on, { current: { digest: SAMPLE, tasks: SAMPLE_TASKS } })

  await $.session.start({ cwd: '/Users/x/work/Claude-AI', surface: 'desktop', isInteractive: true })
  await clock.advance(0)

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount(pane(surface, { placement: 'full', bodyColumns: 140 }))
    // 1. verdict
    expect(await ui.find({ type: 'Text', text: '▲ 2 чекають на тебе · відповісти 1 · схвалити 1 · найдовше 12 хв' })).toBeDefined()
    // 2. counters
    for (const [k, n] of [['n-wait', '2'], ['n-work', '1'], ['n-silent', '1'], ['n-done', '1']] as const) {
      expect((await ui.find({ key: k }))?.text.match(/^\d+/)?.[0]).toBe(n)
    }
    for (const label of ['▲ Чекає на тебе', '● Працює', '■ Мовчить', '✓ Готово']) {
      expect(await ui.find({ type: 'Text', text: label })).toBeDefined()
    }
    // 3. two columns; waiting cards, longest wait first (brief 12 min, question 5 min)
    expect(await ui.find({ key: 'columns' })).toBeDefined()
    expect(await ui.find({ key: 'column' })).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: 'Чекає на тебе, найдовше згори' })).toBeDefined()
    const kinds = (await ui.findAll({ type: 'Text', text: /^ (▲ Питання|◆ План на схвалення|◎ Довга ціль) $/ })).map(t => t.text.trim())
    expect(kinds).toEqual(['◆ План на схвалення', '▲ Питання'])
    expect(await ui.find({ type: 'Text', text: 'чекає 12 хв' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'чекає 5 хв' })).toBeDefined()
    // folder chips in the folder's colour
    const tradingChips = await ui.findAll({ type: 'Text', text: ' trading ' })
    expect(tradingChips.length).toBeGreaterThan(0)
    expect(tradingChips[0]?.props.color).toBe('#1D5FD0')
    // recommended option first, marked by a symbol and a word
    expect((await ui.find({ key: 'opt-sim-Q1-1' }))?.props.label).toBe('1 · taker ★ раджу')
    expect((await ui.find({ key: 'opt-sim-Q1-2' }))?.props.label).toBe('2 · maker')
    expect(await ui.find({ key: 'opt-sim-Q1-3' })).toBeUndefined()
    // the first card's main action is filled amber with dark text
    expect((await ui.find({ type: 'Text', text: 'так на брифи' }))?.props.color).toBe('#FFFFFF')
    // context hidden until asked
    expect(await ui.find({ type: 'Text', text: /порівняти з живими угодами/ })).toBeUndefined()
    // 4. lanes per folder with a segmented bar and state words
    expect(await ui.find({ type: 'Text', text: 'Робота по папках' })).toBeDefined()
    expect((await ui.find({ type: 'Text', text: '▌trading' }))?.props.color).toBe('#1D5FD0')
    expect(await ui.find({ type: 'Text', text: '▌shop' })).toBeDefined()
    for (const state of ['✓ готово', '● працює 9 хв', '▲ чекає тебе', '■ мовчить 41 хв', '○ не почато']) {
      expect(await ui.find({ type: 'Text', text: state })).toBeDefined()
    }
    expect(await ui.find({ type: 'Text', text: '1 з 4 готово' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: '0 з 3 готово' })).toBeDefined()
    // one bar component for tasks and goals: full width, one thickness, a part per chunk
    const sp = SP[surface]
    for (const k of ['bar-sim', 'bar-pay', 'gbar-video-100']) {
      const b = await ui.find({ key: k })
      expect(b?.type).toBe('Box')
      expect(b?.props.width).toBe('100%')
      expect(b?.props.height).toBe(sp.BAR_H)
    }
    expect(await ui.find({ key: 'bar-sim-3' })).toBeDefined()
    expect(await ui.find({ key: 'bar-sim-4' })).toBeUndefined()
    expect((await ui.find({ key: 'gbar-video-100-0' }))?.props.flexGrow).toBe(50)
    if (surface === 'desktop') {
      // only the header's dot grid is an Svg now
      expect(await ui.findAll({ type: 'Svg' })).toHaveLength(1)
      expect(await ui.find({ type: 'Text', text: /^■$/ })).toBeUndefined()
    } else {
      // the terminal has no Svg: each part carries its state's symbol
      expect(await ui.findAll({ type: 'Svg' })).toHaveLength(0)
      expect((await ui.findAll({ type: 'Text', text: /^■$/ })).length).toBe(1)
      expect((await ui.findAll({ type: 'Text', text: /^○$/ })).length).toBe(1)
    }
    // every container uses the shared padding; the lane's colour edge takes one cell of its left padding
    for (const k of ['card-b-pay', 'card-q-sim-Q1', 'goals', 'handled-card', 'timeline-card', 'n-wait', 'n-done']) {
      const box = await ui.find({ key: k })
      expect([k, box?.props.paddingX, box?.props.paddingY]).toEqual([k, sp.PAD_X, sp.PAD_Y])
    }
    for (const f of ['trading', 'shop']) {
      const lb = await ui.find({ key: `lane-body-${f}` })
      expect([lb?.props.paddingLeft, lb?.props.paddingRight, lb?.props.paddingY]).toEqual([sp.PAD_X - 1, sp.PAD_X, sp.PAD_Y])
      expect((await ui.find({ key: `lane-${f}` }))?.props.borderStyle).toBe('round')
    }
    expect((await ui.find({ key: 'card-b-pay' }))?.props.borderStyle).toBe('bold')
    expect((await ui.find({ key: 'card-q-sim-Q1' }))?.props.borderStyle).toBe('round')
    // equal tiles
    const tw = await Promise.all(['n-wait', 'n-work', 'n-silent', 'n-done'].map(async k => (await ui.find({ key: k }))?.props.width))
    expect(new Set(tw).size).toBe(1)
    // same gap between blocks, columns and cards
    for (const k of ['columns']) expect((await ui.find({ key: k }))?.props.columnGap).toBe(sp.GAP)
    for (const k of ['left', 'right', 'waiting', 'work', 'bottom']) expect((await ui.find({ key: k }))?.props.rowGap).toBe(sp.GAP)
    // no native Input in waiting cards: "своя відповідь" is a button like the options
    expect(await ui.findAll({ type: 'Input' })).toHaveLength(0)
    expect((await ui.find({ key: 'own-sim-Q1' }))?.type).toBe('Button')
    expect((await ui.find({ key: 'own-sim-Q1' }))?.props.label).toBe('своя відповідь')
    // long goals under the lanes
    expect(await ui.find({ type: 'Text', text: 'Довгі цілі' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'trading · етап 2/4 · щоночі' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'прогрес 50 з 100 · 50%' })).toBeDefined()
    expect(await ui.find({ key: 'gbar-video-100' })).toBeDefined()
    // 5. bottom collapsed
    expect(await ui.find({ key: 'handled' })).toBeDefined()
    expect((await ui.find({ key: 'handled' }))?.props.label).toBe('Вирішено без тебе: 2 · переглянути ▾')
    expect(await ui.find({ type: 'Text', text: /Якою мовою писати ядро/ })).toBeUndefined()
    await ui.unmount()
  }

  const ui = await $.ui.mount(pane('desktop', { placement: 'full', bodyColumns: 140 }))
  await ui.press({ key: 'opt-sim-Q1-1' })
  await ui.press({ key: 'opt-sim-Q1-2' })
  await ui.press({ key: 'own-sim-Q1' })
  await ui.press({ key: 'brief-yes-pay' })
  await ui.press({ key: 'handled' })
  expect(await ui.find({ type: 'Text', text: /Якою мовою писати ядро/ })).toBeDefined()
  await ui.press({ key: 'ok-sim-Q2' })
  await ui.press({ key: 'chg-sim-Q3' })
  expect(filled).toEqual([
    'sim Q1: taker',
    'sim Q1: maker',
    'sim Q1: ',
    'pay так на брифи',
    'sim Q2: ок',
    'sim Q3: змінити на ',
  ])

  await ui.press({ key: 'ctx-sim-Q1' })
  expect(await ui.find({ type: 'Text', text: /порівняти з живими угодами/ })).toBeDefined()

  // timeline collapsed, then grouped by day, newest first
  expect(await ui.find({ type: 'Text', text: /частина core → працює/ })).toBeUndefined()
  await ui.press({ key: 'timeline' })
  const days = await ui.findAll({ type: 'Text', text: /^\d\d\.\d\d$/ })
  expect(days.map(d => d.text)).toEqual(['15.12', '14.12'])
  expect(await ui.find({ type: 'Text', text: /частина core → працює/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /бриф для частини core написано/ })).toBeDefined()
  await ui.unmount()

  // digit hotkeys only on the first question, only while the pane has the keys
  const hot = await $.ui.mount(pane('desktop', { placement: 'full', bodyColumns: 140, isFocused: true }))
  expect((await hot.find({ key: 'opt-sim-Q1-1' }))?.props.hotkey).toBe('1')
  expect((await hot.find({ key: 'brief-yes-pay' }))?.props.hotkey).toBeUndefined()
  await hot.unmount()

  // the band above the prompt counts what waits
  const band = await $.ui.mount({
    plugin: 'board-pane',
    component: 'AbovePrompt',
    surface: 'desktop',
    props: {
      hasSurvey: false,
      isCollapsed: false,
      isWorking: false,
      maxRows: 4,
      bodyColumns: 80,
      scroll: { offset: 0, bodyRows: 4 },
      view: {},
    },
  })
  expect(await band.find({ type: 'Text', text: /2 чекають на тебе/ })).toBeDefined()
  expect(await band.find({ key: 'band-open' })).toBeDefined()
  await band.unmount()
})

test('narrow dock: one column, same order, same colours; widget is a glance', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  engine(on, { current: { digest: SAMPLE, tasks: SAMPLE_TASKS } })
  await $.session.start({ cwd: '/Users/x/work/Claude-AI', surface: 'desktop', isInteractive: true })
  await clock.advance(0)

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount(pane(surface, { placement: 'dock', bodyColumns: 44 }))
    expect(await ui.find({ key: 'column' })).toBeDefined()
    expect(await ui.find({ key: 'columns' })).toBeUndefined()
    const all = await texts(ui)
    const order = ['▲ 2 чекають на тебе · відповісти 1 · схвалити 1 · найдовше 12 хв', '▲ Чекає на тебе', 'Чекає на тебе, найдовше згори', 'Робота по папках', 'Довгі цілі']
    const pos = order.map(t => all.indexOf(t))
    expect(pos.every(p => p >= 0)).toBe(true)
    expect([...pos].sort((a, b) => a - b)).toEqual(pos)
    expect((await ui.find({ type: 'Text', text: '▌trading' }))?.props.color).toBe('#1D5FD0')
    expect((await ui.find({ key: 'n-wait' }))?.text).toBe('2▲ Чекає на тебе')
    await ui.unmount()
  }

  // a wide dock gets the two columns without the full seat
  const wideDock = await $.ui.mount(pane('terminal', { placement: 'dock', bodyColumns: 120 }))
  expect(await wideDock.find({ key: 'columns' })).toBeDefined()
  await wideDock.unmount()

  const widget = await $.ui.mount(pane('desktop', { placement: 'widget', bodyColumns: 40 }))
  expect(await widget.find({ key: 'n-wait' })).toBeDefined()
  expect(await widget.find({ type: 'Text', text: 'Робота по папках' })).toBeUndefined()
  await widget.unmount()
})

test('nothing waiting: verdict says so, counters still drawn', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  const calm = {
    ...SAMPLE,
    goals: [],
    waiting: [],
    briefs: [],
    work: SAMPLE.work.filter(w => w.task === 'sim' && w.chunk !== 'load'),
  }
  engine(on, { current: { digest: calm, tasks: SAMPLE_TASKS.slice(0, 1) } })
  await $.session.start({ cwd: '/Users/x/work/Claude-AI', surface: 'desktop', isInteractive: true })
  await clock.advance(0)
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount(pane(surface, { placement: 'full', bodyColumns: 140 }))
    expect(await ui.find({ type: 'Text', text: '✓ Нічого не чекає' })).toBeDefined()
    expect((await ui.find({ key: 'n-wait' }))?.text).toBe('0▲ Чекає на тебе')
    expect(await ui.find({ type: 'Text', text: /^ ▲ Питання $/ })).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: '▌trading' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'Довгі цілі' })).toBeUndefined()
    await ui.unmount()
  }
})

test('break cases: 0 chunks, 6 options, long text, folder with spaces, 3 folders, no goals, goal at a gate', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  const long = 'Дуже довге питання українською, '.repeat(12) + 'чи брати реальні записи стакана?'
  const digest = {
    ...EMPTY,
    waiting: [
      {
        id: 'Q7',
        ts: at('18:00'),
        task: 'a',
        chunk: 'x',
        question: long,
        options: ['один', 'два', 'три', 'чотири', "п'ять", 'шість'],
        recommended: 'шість',
      },
    ],
    work: [
      { task: 'b', chunk: 'y', subject: 'Частина з дуже довгою назвою, яка має переноситись, а не обрізатись ніде', status: 'failed', updated: null },
      { task: 'c', chunk: 'z', subject: 'Огляд', status: 'review' },
    ],
    goals_waiting: [{ slug: 'shop', waits_for: 'який провайдер?' }],
    goals: [{ slug: 'shop', folder: '/Users/x/work/my shop', status: 'gate', updated: '2026-12-15 17:00' }],
  }
  const tasks = [
    { slug: 'a', title: 'Нова задача без частин', folder: '/Users/x/work/my shop', status: 'open' },
    { slug: 'b', title: 'Друга', folder: '/Users/x/work/trading', status: 'open' },
    { slug: 'c', title: 'Третя', folder: '/Users/x/work/web/', status: 'open' },
  ]
  const filled = engine(on, { current: { digest, tasks } })
  await $.session.start({ cwd: '/Users/x/work/Claude-AI', surface: 'desktop', isInteractive: true })
  await clock.advance(0)

  for (const surface of ['terminal', 'desktop'] as const) {
    for (const p of [{ placement: 'dock' as const, bodyColumns: 30 }, { placement: 'full' as const, bodyColumns: 200 }]) {
      const ui = await $.ui.mount(pane(surface, p))
      // the goal (since 17:00) waits longer than the question (since 18:00)
      const kinds = (await ui.findAll({ type: 'Text', text: /^ (▲ Питання|◆ План на схвалення|◎ Довга ціль) $/ })).map(t => t.text.trim())
      expect(kinds).toEqual(['◎ Довга ціль', '▲ Питання'])
      expect(await ui.find({ type: 'Text', text: 'чекає 2 год' })).toBeDefined()
      // the recommended 6th option is shown first; 2 more are named for typing
      expect((await ui.find({ key: 'opt-a-Q7-1' }))?.props.label).toBe('1 · шість ★ раджу')
      expect(await ui.find({ key: 'opt-a-Q7-5' })).toBeUndefined()
      expect(await ui.find({ type: 'Text', text: /^Ще 2 варіанти: чотири, п'ять\./ })).toBeDefined()
      // 4 options + "своя відповідь" in one wrapping row, no native Input
      const acts = await ui.find({ key: 'card-q-a-Q7' })
      expect(acts).toBeDefined()
      expect(await ui.find({ key: 'own-a-Q7' })).toBeDefined()
      expect(await ui.findAll({ type: 'Input' })).toHaveLength(0)
      // a goal at a gate is the first card: thicker amber border
      expect((await ui.find({ key: 'card-gw-shop' }))?.props.borderStyle).toBe('bold')
      // long text kept whole and wrapping
      const q = await ui.find({ type: 'Text', text: /чи брати реальні записи стакана\?$/ })
      expect(q?.props.wrap).toBe('wrap')
      // 3 lanes, one with a space in its name; a task with no chunks says so
      for (const f of ['▌my shop', '▌trading', '▌web']) expect(await ui.find({ type: 'Text', text: f })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: '○ Частин ще немає: головна сесія пише план.' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: '✕ не вдалося' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: '● працює' })).toBeDefined()
      // a gate goal is listed under goals; no progress bar without numbers
      expect(await ui.find({ type: 'Text', text: '▲ чекає твого «так»' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: /^прогрес/ })).toBeUndefined()
      await ui.unmount()
    }
  }
  const ui = await $.ui.mount(pane('terminal', { bodyColumns: 30 }))
  await ui.press({ key: 'goal-yes-shop' })
  await ui.press({ key: 'opt-a-Q7-1' })
  await ui.press({ key: 'own-a-Q7' })
  await ui.press({ key: 'goal-own-shop' })
  expect(filled).toEqual(['ціль shop: так', 'a Q7: шість', 'a Q7: ', 'ціль shop: '])
  await ui.unmount()
})

test('bad JSON keeps the last good data and says why', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  const seed: { current: Seed } = { current: { digest: SAMPLE, tasks: SAMPLE_TASKS } }
  engine(on, seed)

  await $.session.start({ cwd: '/Users/x/work/Claude-AI', surface: 'desktop', isInteractive: true })
  await clock.advance(0)
  seed.current = 'not json'
  await clock.advance(10_000)

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount(pane(surface, { placement: 'full', bodyColumns: 140 }))
    expect(await ui.find({ type: 'Text', text: /Який тип ордерів моделювати/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /^✕ дошка не прочиталась: / })).toBeDefined()
    await ui.unmount()
  }
})

test('digest unreadable from the start: error line and what to check', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  engine(on, { current: { exitCode: 2, stderr: 'error: board root missing' } })
  await $.session.start({ cwd: '/Users/x/work/Claude-AI', surface: 'desktop', isInteractive: true })
  await clock.advance(0)
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount(pane(surface))
    expect(await ui.find({ type: 'Text', text: /^✕ дошка не прочиталась: команда board вийшла з кодом 2: error: board root missing$/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'Перевір у терміналі: board digest --json' })).toBeDefined()
    await ui.unmount()
  }
})

test('another folder: no refresh until /board, which opens the web board, not the pane', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  let runs = 0
  const argvs: string[][] = []
  const opens: { placement?: string }[] = []
  on('command.register', () => ({ value: { command: 'board' } }))
  on('ui.open', (_, e) => {
    opens.push(e)
    return { value: { isPlaced: true } }
  })
  on('ui.panes', () => ({ value: [] }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', (_, e) => {
    runs += 1
    argvs.push([...e.argv])
    return {
      value: {
        exitCode: 0,
        stdout: JSON.stringify(e.argv.includes('digest') ? EMPTY : []),
        stderr: '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })

  await $.session.start({ cwd: '/Users/x/work/trading', surface: 'desktop', isInteractive: true })
  await clock.advance(30_000)
  expect(runs).toBe(0)
  expect(opens).toHaveLength(0)

  const r = await $.command.run({
    command: 'board',
    args: '',
    origin: { kind: 'composer' },
    presentation: { isFullscreen: false, columns: 120 },
  })
  await clock.advance(0)
  expect(opens).toHaveLength(0)
  expect(argvs).toEqual([['/bin/sh', '-c', 'exec "$HOME/.claude/bin/board" "$@"', 'board', 'open']])
  expect(r).toEqual({ text: 'Дошку відкрито в браузері.' })
})

test('/board when the web board cannot open: says why and falls back to the full pane', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  const opens: { placement?: string }[] = []
  on('command.register', () => ({ value: { command: 'board' } }))
  on('ui.open', (_, e) => {
    opens.push(e)
    return { value: { isPlaced: true } }
  })
  on('ui.panes', () => ({ value: [] }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', (_, e) => ({
    value: e.argv.includes('open')
      ? { exitCode: 3, stdout: '', stderr: 'refused: сервер дошки не запустився', isStdoutTruncated: false, isStderrTruncated: false }
      : { exitCode: 0, stdout: JSON.stringify(e.argv.includes('digest') ? EMPTY : []), stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  await $.session.start({ cwd: '/Users/x/work/trading', surface: 'desktop', isInteractive: true })
  const r = await $.command.run({
    command: 'board',
    args: '',
    origin: { kind: 'composer' },
    presentation: { isFullscreen: false, columns: 120 },
  })
  await clock.advance(0)
  expect(opens).toHaveLength(1)
  expect(opens[0]?.placement).toBe('full')
  expect(r).toEqual({ text: 'Веб-дошку не відкрито: board open вийшов з кодом 3: refused: сервер дошки не запустився. Відкрито панель.' })
})

test('assistant folder: the pane is not opened by itself; the band counts and its button opens the web board', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  const opens: unknown[] = []
  const argvs: string[][] = []
  engine(on, { current: { digest: SAMPLE, tasks: SAMPLE_TASKS } }, opens, argvs)
  await $.session.start({ cwd: '/Users/x/work/Claude-AI', surface: 'desktop', isInteractive: true })
  await clock.advance(0)
  expect(opens).toHaveLength(0)
  const band = await $.ui.mount({
    plugin: 'board-pane',
    component: 'AbovePrompt',
    surface: 'desktop',
    props: { hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 4, bodyColumns: 80, scroll: { offset: 0, bodyRows: 4 }, view: {} },
  })
  expect(await band.find({ type: 'Text', text: /2 чекають на тебе/ })).toBeDefined()
  await band.press({ key: 'band-open' })
  expect(argvs.some(a => a.at(-2) === 'board' && a.at(-1) === 'open')).toBe(true)
  expect(opens).toHaveLength(0)
  await band.unmount()
})

test('/board where neither the web board nor the pane can be shown says why', async ($, on) => {
  mock.clock(on, { now: NOW })
  on('command.register', () => ({ value: { command: 'board' } }))
  on('ui.open', () => ({ value: { isPlaced: false, reason: 'no-surface: nothing attached' } }))
  on('ui.panes', () => ({ value: [] }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', (_, e) => ({
    value: e.argv.includes('open')
      ? { exitCode: 2, stdout: '', stderr: 'error: no browser', isStdoutTruncated: false, isStderrTruncated: false }
      : { exitCode: 0, stdout: JSON.stringify(EMPTY), stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  await $.session.start({ cwd: '/Users/x/work/trading', surface: 'desktop', isInteractive: true })
  const r = await $.command.run({
    command: 'board',
    args: '',
    origin: { kind: 'composer' },
    presentation: { isFullscreen: false, columns: 120 },
  })
  expect(r).toEqual({
    text: 'Веб-дошку не відкрито: board open вийшов з кодом 2: error: no browser. Панель відкрито, але зараз не показано: no-surface: nothing attached',
  })
})

// Captured from `board digest --all --json` and `board task list --json` on a throwaway BOARD_ROOT
// filled by /tmp/board-pane-sample/make.sh (board.py with the `updated` field), 2026-12-15.
const REAL_DIGEST = {"waiting": [{"id": "Q1", "ts": "2026-12-15T18:18:56+07:00", "chunk": "load", "from": "local_load", "question": "Який тип ордерів моделювати?", "context": "", "options": ["taker", "maker"], "recommended": "taker", "why": "як у живій торгівлі", "gate": true, "status": "waiting-owner", "answer": null, "answered_ts": null, "reviewed": false, "task": "sim"}], "briefs": [{"task": "pay", "chunk": "api", "subject": "Платіжний API"}, {"task": "pay", "chunk": "ui", "subject": "Екран оплати"}], "auto_closed": [{"id": "Q2", "ts": "2026-12-15T18:18:56+07:00", "chunk": "core", "from": "local_core", "question": "Якою мовою писати ядро?", "context": "", "options": ["Go", "Rust"], "recommended": "Go", "why": "як у trading-core", "gate": false, "status": "auto-closed", "answer": "Go", "answered_ts": "2026-12-15T18:18:56+07:00", "reviewed": false, "task": "sim"}, {"id": "Q3", "ts": "2026-12-15T18:18:57+07:00", "chunk": "core", "from": "local_core", "question": "Крок часу?", "context": "", "options": ["1 мс", "10 мс"], "recommended": "1 мс", "why": "точніше", "gate": false, "status": "auto-closed", "answer": "1 мс", "answered_ts": "2026-12-15T18:18:57+07:00", "reviewed": false, "task": "sim"}], "work": [{"task": "pay", "chunk": "api", "subject": "Платіжний API", "status": "briefed", "owner": null, "updated": "2026-12-15T18:18:56+07:00"}, {"task": "pay", "chunk": "ui", "subject": "Екран оплати", "status": "briefed", "owner": null, "updated": "2026-12-15T18:18:56+07:00"}, {"task": "pay", "chunk": "tests", "subject": "Тести", "status": "pending", "owner": null, "updated": "2026-12-15T18:18:54+07:00"}, {"task": "sim", "chunk": "research", "subject": "Дослідження", "status": "done", "owner": "local_research", "updated": "2026-12-15T18:18:56+07:00"}, {"task": "sim", "chunk": "core", "subject": "Ядро симулятора", "status": "approved", "owner": "local_core", "updated": "2026-12-15T18:18:55+07:00"}, {"task": "sim", "chunk": "load", "subject": "Завантаження даних", "status": "approved", "owner": "local_load", "updated": "2026-12-15T18:18:56+07:00"}, {"task": "sim", "chunk": "match", "subject": "Звірка з угодами", "status": "approved", "owner": "local_match", "updated": "2026-12-15T18:18:56+07:00"}], "goals": [{"folder": "/Users/x/work/trading", "goal_file": "/x/g.md", "status": "running", "stage": "2/4", "progress": "50/100", "cadence": "nightly", "updated": "2026-12-15 01:00", "slug": "video-100"}], "goals_waiting": [], "stalled": [], "events": [{"ts": "2026-12-15T18:18:57+07:00", "who": "local_core", "kind": "ask", "text": "Q3 auto-closed (core): Крок часу?", "task": "sim"}, {"ts": "2026-12-15T18:18:56+07:00", "who": "local_core", "kind": "ask", "text": "Q2 auto-closed (core): Якою мовою писати ядро?", "task": "sim"}, {"ts": "2026-12-15T18:18:56+07:00", "who": "local_load", "kind": "ask", "text": "Q1 waiting-owner (load): Який тип ордерів моделювати?", "task": "sim"}, {"ts": "2026-12-15T18:18:56+07:00", "who": "local_research", "kind": "status", "text": "chunk research → done: notes.md", "task": "sim"}, {"ts": "2026-12-15T18:18:56+07:00", "who": "local_match", "kind": "claim", "text": "chunk match claimed by local_match", "task": "sim"}, {"ts": "2026-12-15T18:18:56+07:00", "who": "local_main", "kind": "approve", "text": "brief for chunk match approved", "task": "sim"}, {"ts": "2026-12-15T18:18:56+07:00", "who": "local_main", "kind": "brief", "text": "brief for chunk match written", "task": "sim"}, {"ts": "2026-12-15T18:18:56+07:00", "who": "local_load", "kind": "claim", "text": "chunk load claimed by local_load", "task": "sim"}, {"ts": "2026-12-15T18:18:56+07:00", "who": "local_main", "kind": "brief", "text": "brief for chunk ui written", "task": "pay"}, {"ts": "2026-12-15T18:18:56+07:00", "who": "local_main", "kind": "brief", "text": "brief for chunk api written", "task": "pay"}]}
const REAL_TASKS = [{"slug": "pay", "title": "Оплата", "folder": "/Users/x/work/shop", "owner_words": "pay", "status": "open", "created": "2026-12-15T18:18:52+07:00", "main_session": "local_main"}, {"slug": "sim", "title": "Симулятор", "folder": "/Users/x/work/trading", "owner_words": "sim", "status": "open", "created": "2026-12-15T18:18:52+07:00", "main_session": "local_main"}]

test('real board.py output renders every block on both surfaces', async ($, on) => {
  const clock = mock.clock(on, { now: Date.parse('2026-12-15T18:30:00+07:00') })
  engine(on, { current: { digest: REAL_DIGEST, tasks: REAL_TASKS } })
  await $.session.start({ cwd: '/Users/x/work/Claude-AI', surface: 'desktop', isInteractive: true })
  await clock.advance(0)
  for (const surface of ['terminal', 'desktop'] as const) {
    for (const p of [{ placement: 'full' as const, bodyColumns: 160 }, { placement: 'dock' as const, bodyColumns: 46 }]) {
      const ui = await $.ui.mount(pane(surface, p))
      expect(await ui.find({ type: 'Text', text: /^▲ 2 чекають на тебе · відповісти 1 · схвалити 1 · найдовше 11 хв$/ })).toBeDefined()
      expect(await ui.find({ key: 'n-wait' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: 'Q1. Який тип ордерів моделювати?' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: '▌trading' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: '▌shop' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: 'video-100' })).toBeDefined()
      expect((await ui.find({ key: 'handled' }))?.props.label).toBe('Вирішено без тебе: 2 · переглянути ▾')
      expect(await ui.find({ key: 'timeline' })).toBeDefined()
      await ui.unmount()
    }
  }
})
