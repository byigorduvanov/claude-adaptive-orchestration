import { atom, read, update } from 'claude-code'
import type { ElementConstructor, EngineInterface, Register, RenderChildren, SvgProps } from 'claude-code'

import type {
  BoardEvent,
  BoardView,
  Brief,
  Digest,
  Goal,
  GoalWaiting,
  PaneUi,
  Question,
  TaskInfo,
  WorkRow,
} from '../types'

const PANE = 'board'
const TITLE = 'Дошка'
// the mod has no HOME of its own, so a shell finds the installed command
const BOARD = ['/bin/sh', '-c', 'exec "$HOME/.claude/bin/board" "$@"', 'board'] as const
const EVERY_MS = 10_000
// the assistant folder: here the board refreshes by itself
const HOME_DIR = '/work/Claude-AI'
const MAX_OPTIONS = 4
const MAX_EVENTS = 15
// from this many body columns a docked pane also gets the two-column layout
const WIDE_COLUMNS = 100
const EXAMPLE_TASK =
  'Задача для trading: зроби симулятор затримок для арбітражу і покажи результат на сторінці.'

// The pane paints its own light look (owner 2026-12-15: the dark one was rejected, "біла тема най буде").
// Every text colour below is at least 4.5:1 on PAGE, PANEL and RAISED (light palette, 0.3.2).
const C = {
  page: '#F5F7FB',
  panel: '#FFFFFF',
  raised: '#FFFFFF',
  line: '#CBD4E4',
  text: '#111827',
  muted: '#566076',
  amber: '#B45309',
  amberTint: '#FFF7DB',
  onAmber: '#FFFFFF',
  blue: '#1D5FD0',
  blueTint: '#E3EEFF',
  red: '#C62838',
  redTint: '#FDE7EA',
  green: '#0F7B4F',
  greenTint: '#DDF5EA',
  violet: '#6B46D9',
  violetTint: '#ECE7FF',
  // segment fill only: too light for text
  idleFill: '#B6BFD1',
} as const

// One spacing scale for every block (owner 2026-12-15: "вирівняй все"). Numbers are character
// cells; on desktop a spacing cell measured ~8 px across and ~10 px down, a height cell one line.
// The terminal draws whole rows, so it gets the tight set of the same names.
//   GAP    between blocks and containers, across and down (columns, tiles, cards, lanes)
//   PAD_X  / PAD_Y  inside every container (cards, lanes, goals, tiles, footer, error)
//   ROW    between the groups inside a container (meta / body / actions; title / bar / rows)
//   BTN_X  inside every button card
//   BAR_H  thickness of every bar (task segments and goal progress)
//   PAGE_X the page's own left and right edge
export type Scale = { GAP: number; PAD_X: number; PAD_Y: number; ROW: number; BTN_X: number; BAR_H: number; PAGE_X: number }
export const SCALE: { roomy: Scale; tight: Scale } = {
  roomy: { GAP: 2, PAD_X: 2, PAD_Y: 1, ROW: 1, BTN_X: 1, BAR_H: 1, PAGE_X: 2 },
  tight: { GAP: 1, PAD_X: 1, PAD_Y: 0, ROW: 0, BTN_X: 1, BAR_H: 1, PAGE_X: 1 },
}
// the small gap between a bar's segments: a step name, drawn ~4 px on desktop, one cell on the terminal
const SEG_GAP = 'xs' as const

// trading first, then the rest by a stable hash of the folder's base name
const FOLDER_COLORS = ['#1D5FD0', '#6B46D9', '#0B7F74', '#C2410C', '#BE185D'] as const

export function folderColor(name: string): string {
  const n = name.trim().toLowerCase()
  if (n === 'trading') return FOLDER_COLORS[0]
  let h = 0
  for (const ch of n) h = (h * 31 + (ch.codePointAt(0) ?? 0)) >>> 0
  return FOLDER_COLORS[1 + (h % 4)] ?? FOLDER_COLORS[1]
}

// Change a tag when the fields change: it declines what an earlier version stored.
const view = atom(
  { plugin: 'board-pane', key: 'view' } as const,
  { digest: null, tasks: [], error: null, updated: null, isLive: false } as BoardView,
  { shape: 'view-2' },
)
const paneUi = atom(
  { plugin: 'board-pane', key: 'ui' } as const,
  { shownContext: [], showTimeline: false, showHandled: false } as PaneUi,
  { shape: 'ui-2' },
)

// ---------- data ----------

const arr = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : [])

export function normalize(raw: unknown): Digest {
  if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('відповідь не схожа на дошку (не об’єкт)')
  }
  const r = raw as Record<string, unknown>
  if (!Array.isArray(r.waiting) || !Array.isArray(r.work)) {
    throw new Error('у відповіді немає полів waiting/work')
  }
  // A newer board lists one final brief per task (`finals`) and leaves `briefs` empty: show its parts as before.
  const ready = new Set(arr<{ task: string; waiting?: boolean }>(r.finals).filter(f => f.waiting).map(f => f.task))
  const parts = (r.work as Brief[]).filter(w => ready.has(w.task) && (w as { status?: string }).status === 'briefed')
  return {
    waiting: arr<Question>(r.waiting).map(q => ({ ...q, options: arr<string>(q.options) })),
    briefs: [...arr<Brief>(r.briefs), ...parts],
    auto_closed: arr(r.auto_closed),
    work: arr(r.work),
    goals: arr(r.goals),
    goals_waiting: arr(r.goals_waiting),
    stalled: arr(r.stalled),
    events: arr(r.events),
  }
}

const brief = (e: unknown): string => {
  const s = e instanceof Error ? e.message : String(e)
  return s.replace(/\s+/g, ' ').trim().slice(0, 160) || 'без пояснення'
}

const parseTs = (ts?: string | null): number | null => {
  const t = Date.parse(ts ?? '')
  return Number.isFinite(t) ? t : null
}

// "2026-12-15T15:44:16+07:00" -> day "15.12", time "15:44" (the board's own local time)
function dayOf(ts?: string): string {
  const m = /^\d{4}-(\d\d)-(\d\d)T/.exec(ts ?? '')
  return m ? `${m[2]}.${m[1]}` : '—'
}
function timeOf(ts?: string): string {
  const m = /T(\d\d:\d\d)/.exec(ts ?? '')
  return m?.[1] ?? ''
}

// How long since `t`: "щойно", "12 хв", "3 год", "2 дн"; '' when unknown.
export function since(t: number | null, now: number): string {
  if (t === null || now <= 0 || now < t) return ''
  const min = Math.floor((now - t) / 60_000)
  if (min < 1) return 'щойно'
  if (min < 60) return `${min} хв`
  const h = Math.floor(min / 60)
  if (h < 24) return `${h} год`
  return `${Math.floor(h / 24)} дн`
}

// Ukrainian plural: one / few (2-4) / many
function plural(n: number, one: string, few: string, many: string): string {
  const d = n % 10
  const dd = n % 100
  if (d === 1 && dd !== 11) return one
  if (d >= 2 && d <= 4 && (dd < 12 || dd > 14)) return few
  return many
}

// Every state is a symbol + a word; the colour only repeats them.
type ChunkState = { id: string; symbol: string; word: string; color: string; fill: string; timed: boolean }
const STATE = {
  working: { id: 'working', symbol: '●', word: 'працює', color: C.blue, fill: C.blue, timed: true },
  waiting: { id: 'waiting', symbol: '▲', word: 'чекає тебе', color: C.amber, fill: C.amber, timed: false },
  silent: { id: 'silent', symbol: '■', word: 'мовчить', color: C.red, fill: C.red, timed: true },
  done: { id: 'done', symbol: '✓', word: 'готово', color: C.green, fill: C.green, timed: false },
  idle: { id: 'idle', symbol: '○', word: 'не почато', color: C.muted, fill: C.idleFill, timed: false },
  failed: { id: 'failed', symbol: '✕', word: 'не вдалося', color: C.red, fill: C.red, timed: false },
} satisfies Record<string, ChunkState>

export function chunkState(w: WorkRow, d: Digest): ChunkState {
  if (w.status === 'done') return STATE.done
  if (w.status === 'failed') return STATE.failed
  if (d.stalled.some(s => s.task === w.task && s.chunk === w.chunk)) return STATE.silent
  if (d.waiting.some(q => q.task === w.task && q.chunk === w.chunk)) return STATE.waiting
  // a brief waits for the owner's approval
  if (w.status === 'blocked' || w.status === 'briefed') return STATE.waiting
  if (w.status === 'in_progress' || w.status === 'approved' || w.status === 'review') {
    return STATE.working
  }
  return STATE.idle
}

const GOAL_STATE: Record<string, ChunkState> = {
  running: { ...STATE.working, id: 'running', word: 'іде' },
  'waiting-owner': STATE.waiting,
  gate: { ...STATE.waiting, id: 'gate', word: 'чекає твого «так»' },
  paused: { ...STATE.idle, id: 'paused', symbol: '‖', word: 'пауза' },
  done: STATE.done,
}
const CADENCE: Record<string, string> = {
  nightly: 'щоночі',
  continuous: 'безперервно',
  hourly: 'щогодини',
  daily: 'щодня',
}

// The board's events are written in English internals; the known ones read in Ukrainian.
export function eventText(ev: BoardEvent): string {
  const t = ev.text ?? ''
  const rules: [RegExp, (...m: string[]) => string][] = [
    [/^(Q\d+) auto-closed \(([^)]*)\): (.*)$/, (_, q, c, s) => `${q} вирішено без тебе (${c}): ${s}`],
    [/^(Q\d+) waiting-owner \(([^)]*)\): (.*)$/, (_, q, c, s) => `${q} питання до тебе (${c}): ${s}`],
    [/^(Q\d+) answered\b(.*)$/, (_, q, s) => `${q} відповідь отримано${s}`],
    [/^chunk (\S+) → (\S+)$/, (_, c, s) => `частина ${c} → ${STATUS_WORD[s] ?? s}`],
    [/^brief for chunk (\S+) written$/, (_, c) => `бриф для частини ${c} написано`],
    [/^brief for chunk (\S+) approved$/, (_, c) => `бриф для частини ${c} затверджено`],
    [/^child (\S+) registered for chunk (\S+)$/, (_, w, c) => `сесія ${w} взялась за частину ${c}`],
    [/^chunk (\S+) claimed by (\S+)$/, (_, c, w) => `частину ${c} взяла сесія ${w}`],
  ]
  for (const [re, fn] of rules) {
    const m = re.exec(t)
    if (m) return fn(...m)
  }
  return t
}
const STATUS_WORD: Record<string, string> = {
  pending: 'не почато',
  briefed: 'бриф готовий',
  approved: 'затверджено',
  in_progress: 'працює',
  blocked: 'стоїть',
  review: 'на перевірці',
  done: 'готово',
  failed: 'не вдалося',
}

// Everything that waits on the owner: questions, briefs to approve, goals at a gate.
export function waitingCount(d: Digest | null): number {
  if (!d) return 0
  const briefTasks = new Set(d.briefs.map(b => b.task))
  return d.waiting.length + briefTasks.size + d.goals_waiting.length
}

function tasksOf(d: Digest, known: TaskInfo[]): TaskInfo[] {
  const out = [...known]
  const seen = new Set(out.map(t => t.slug))
  for (const w of [...d.work, ...d.waiting, ...d.auto_closed, ...d.briefs]) {
    if (!seen.has(w.task)) {
      seen.add(w.task)
      out.push({ slug: w.task, title: w.task, folder: '' })
    }
  }
  return out
}

const base = (p: string) => p.replace(/\/+$/, '').split('/').pop() ?? p
const NO_FOLDER = 'без папки'
const folderName = (p?: string | null) => (p ? base(p) || NO_FOLDER : NO_FOLDER)

// One thing that waits on the owner, whatever its kind.
export type WaitItem =
  | { kind: 'question'; key: string; at: number | null; folder: string; task: string; q: Question }
  | { kind: 'brief'; key: string; at: number | null; folder: string; task: string; list: Brief[] }
  | { kind: 'goal'; key: string; at: number | null; folder: string; g: GoalWaiting }

// Longest wait first; items with no known age go last, in board order.
export function waitItems(d: Digest, tasks: TaskInfo[]): WaitItem[] {
  const folderOf = (slug: string) => folderName(tasks.find(t => t.slug === slug)?.folder)
  const items: WaitItem[] = []
  for (const q of d.waiting) {
    items.push({ kind: 'question', key: `q-${q.task}-${q.id}`, at: parseTs(q.ts), folder: folderOf(q.task), task: q.task, q })
  }
  for (const task of [...new Set(d.briefs.map(b => b.task))]) {
    const list = d.briefs.filter(b => b.task === task)
    const stamps = list
      .map(b => parseTs(d.work.find(w => w.task === task && w.chunk === b.chunk)?.updated))
      .filter((t): t is number => t !== null)
    items.push({
      kind: 'brief',
      key: `b-${task}`,
      at: stamps.length > 0 ? Math.min(...stamps) : null,
      folder: folderOf(task),
      task,
      list,
    })
  }
  for (const g of d.goals_waiting) {
    const goal = d.goals.find(x => x.slug === g.slug)
    items.push({ kind: 'goal', key: `gw-${g.slug}`, at: parseTs(goal?.updated), folder: folderName(goal?.folder), g })
  }
  return items
    .map((it, i) => ({ it, i }))
    .sort((a, b) => {
      if (a.it.at === null && b.it.at === null) return a.i - b.i
      if (a.it.at === null) return 1
      if (b.it.at === null) return -1
      return a.it.at - b.it.at || a.i - b.i
    })
    .map(x => x.it)
}

// The recommended option first, the rest in the board's order.
export function orderedOptions(q: Question): string[] {
  const rec = q.recommended
  if (!rec || !q.options.includes(rec)) return q.options
  return [rec, ...q.options.filter(o => o !== rec)]
}

// A faint dot grid behind the header strip only (never behind text blocks).
const DOTS_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="56" viewBox="0 0 1600 56">' +
  '<defs><pattern id="d" width="14" height="14" patternUnits="userSpaceOnUse">' +
  '<circle cx="2" cy="2" r="1" fill="#CBD4E4"/></pattern></defs>' +
  '<rect width="1600" height="56" fill="url(#d)"/></svg>'

// ---------- live refresh (module-level: the validator wants $ passed only to top-level functions) ----------

let timer: { cancel: () => void } | undefined
let isBusy = false
let isHomeFolder = false
let shownTitle = TITLE

async function refresh($: EngineInterface): Promise<void> {
  if (isBusy) return
  isBusy = true
  try {
    let digest: Digest | null = null
    let tasks: TaskInfo[] = []
    let error: string | null = null
    try {
      const ran = await $.process.run([...BOARD, 'digest', '--json'], { timeoutMs: 8000 })
      if (ran.exitCode !== 0) {
        error = `команда board вийшла з кодом ${ran.exitCode}: ${brief(ran.stderr || ran.stdout)}`
      } else {
        digest = normalize(JSON.parse(ran.stdout))
      }
    } catch (err) {
      error = brief(err)
    }
    if (digest) {
      try {
        const t = await $.process.run([...BOARD, 'task', 'list', '--json'], { timeoutMs: 8000 })
        tasks = arr<Record<string, unknown>>(JSON.parse(t.stdout))
          .filter(x => x.status === 'open' && typeof x.slug === 'string')
          .map(x => ({
            slug: String(x.slug),
            title: typeof x.title === 'string' && x.title ? x.title : String(x.slug),
            folder: typeof x.folder === 'string' ? x.folder : '',
          }))
      } catch {
        tasks = []
      }
    }
    const now = await $.clock.now()
    const stamp = now > 0 ? new Date(now) : null
    const hhmm = stamp
      ? `${String(stamp.getHours()).padStart(2, '0')}:${String(stamp.getMinutes()).padStart(2, '0')}`
      : null
    const isLive = timer !== undefined
    const saved = await update($, view, old => ({
      digest: digest ?? old.digest,
      tasks: digest ? tasks : old.tasks,
      error,
      updated: digest ? hhmm : old.updated,
      isLive,
    }))
    await retitle($, waitingCount(saved.digest))
  } catch {
    // never throw out of a timer
  } finally {
    isBusy = false
  }
}

// The tab carries the waiting count; only an open pane is retitled (open() would reopen it).
// An unasked open keeps a standing "full" seat, so a retitle never shrinks the pane.
async function retitle($: EngineInterface, n: number): Promise<void> {
  const title = n > 0 ? `${TITLE} (${n})` : TITLE
  if (title === shownTitle) return
  const panes = await $.ui.panes()
  if (!panes.some(p => p.id === PANE)) return
  shownTitle = title
  await $.ui.open({ id: PANE, title })
}

function tick($: EngineInterface): void {
  void refresh($)
}

async function startLive($: EngineInterface): Promise<void> {
  if (!timer) timer = $.clock.every(EVERY_MS, () => tick($))
  await update($, view, old => ({ ...old, isLive: true }))
  await refresh($)
}

async function stopLive($: EngineInterface): Promise<void> {
  timer?.cancel()
  timer = undefined
  await update($, view, old => ({ ...old, isLive: false }))
}

// Asked by the person (/board, the band button): the whole window where the surface has that seat.
// A surface without it opens the pane in its ordinary seat; the render picks the layout from props.
async function openPane($: EngineInterface): Promise<string | null> {
  const n = waitingCount((await read($, view)).digest)
  shownTitle = n > 0 ? `${TITLE} (${n})` : TITLE
  const opened = await $.ui.open({ id: PANE, title: shownTitle, placement: 'full' })
  await startLive($)
  return opened.isPlaced ? null : opened.reason
}

// The live web board (board_server.py): `board open` starts the local server if needed and opens the
// browser. null when it opened, else why not (the caller then falls back to the pane).
async function openWeb($: EngineInterface): Promise<string | null> {
  try {
    const ran = await $.process.run([...BOARD, 'open'], { timeoutMs: 30_000 })
    if (ran.exitCode === 0) return null
    return `board open вийшов з кодом ${ran.exitCode}: ${brief(ran.stderr || ran.stdout)}`
  } catch (err) {
    return brief(err)
  }
}

// /board and the band: the web board first; the pane only when the web board cannot open.
async function openBoard($: EngineInterface): Promise<string> {
  const why = await openWeb($)
  if (why === null) return 'Дошку відкрито в браузері.'
  try {
    const notPlaced = await openPane($)
    if (notPlaced) return `Веб-дошку не відкрито: ${why}. Панель відкрито, але зараз не показано: ${brief(notPlaced)}`
  } catch (err) {
    return `Веб-дошку не відкрито: ${why}. Панель теж не відкрилась: ${brief(err)}`
  }
  return `Веб-дошку не відкрито: ${why}. Відкрито панель.`
}

// Puts the line into the prompt box after what is already typed, on its own line; sends nothing.
async function fill($: EngineInterface, line: string): Promise<void> {
  try {
    const box = await $.prompt.read()
    const glue = box.text !== '' && !/\n$/.test(box.text) ? '\n' : ''
    await $.prompt.fill({ text: glue + line, mode: 'append' })
  } catch {
    // a refused fill leaves the box as it was
  }
}

async function toggleContext($: EngineInterface, k: string): Promise<void> {
  await update($, paneUi, old => ({
    ...old,
    shownContext: old.shownContext.includes(k)
      ? old.shownContext.filter(x => x !== k)
      : [...old.shownContext, k],
  }))
}

async function toggleUi($: EngineInterface, field: 'showTimeline' | 'showHandled'): Promise<void> {
  await update($, paneUi, old => ({ ...old, [field]: !old[field] }))
}

// ---------- hooks ----------

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    try {
      await $.command.register({ name: 'board', description: 'Відкрити дошку' })
      isHomeFolder = e.cwd.replace(/\/+$/, '').endsWith(HOME_DIR)
      // the assistant folder keeps the data fresh for the band above the prompt; the pane is no
      // longer opened by itself (the board lives in the browser, `board open`)
      if (e.isInteractive !== false && isHomeFolder) {
        void startLive($).catch(() => undefined)
      }
    } catch {
      // a refused command or open must not stop the session
    }

    return next(e)
  })

  on('command.run', { command: 'board' }, async $ => ({ text: await openBoard($) }))

  // Outside the assistant folder the refresh runs only while the pane is open.
  on('ui.close', async ($, e, next) => {
    if (e.id === PANE) {
      shownTitle = TITLE
      if (!isHomeFolder) await stopLive($).catch(() => undefined)
    }

    return next(e)
  })

  // ---------- the band above the prompt ----------

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const v = await read($, view)
    const n = waitingCount(v.digest)
    if (e.props.hasSurvey || !v.isLive || n === 0) return next(e)
    const { Box, Text, Button } = $.ui.resolve(e)

    return (
      <Box flexDirection="row" columnGap={1}>
        <Text color="warning" wrap="wrap">
          ▲ {n} {plural(n, 'чекає', 'чекають', 'чекають')} на тебе ·
        </Text>
        <Button
          key="band-open"
          plain
          label="відкрити дошку"
          onPress={async () => {
            await openBoard($)
          }}
        />
      </Box>
    )
  })

  // ---------- the pane ----------

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const els = $.ui.resolve(e)
    const { Box, Text, Button } = els
    const isTerm = e.surface === 'terminal'
    // the terminal has no Svg: there the header has no dot grid
    // (resolve may hand the terminal a stand-in that draws nothing, so the surface decides)
    const Svg = isTerm ? undefined : (els as { Svg?: ElementConstructor<SvgProps> }).Svg
    const S = isTerm ? SCALE.tight : SCALE.roomy
    const v = await read($, view)
    const ui = await read($, paneUi)
    const now = await $.clock.now()
    const cols = Math.max(28, e.props.bodyColumns || 40)
    const inner = cols - 2 * S.PAGE_X
    const placement = e.props.placement
    const isWidget = placement === 'widget'
    const isWide = placement === 'full' || (placement !== 'widget' && cols >= WIDE_COLUMNS)
    const focused = e.props.isFocused === true
    const d = v.digest

    // ---------- the shared pieces: page, container, heading, button, bar ----------

    const page = (children: RenderChildren[]) => (
      <Box
        flexDirection="column"
        width={cols}
        backgroundColor={C.page}
        paddingX={S.PAGE_X}
        paddingY={S.PAD_Y}
        rowGap={S.GAP}
      >
        {children}
      </Box>
    )

    // Every container: white panel, one round line border, the same inner padding.
    const panel = (
      key: string,
      children: RenderChildren[],
      o: { border?: string; bg?: string; isBold?: boolean } = {},
    ) => (
      <Box
        key={key}
        flexDirection="column"
        borderStyle={o.isBold ? 'bold' : 'round'}
        borderColor={o.border ?? C.line}
        backgroundColor={o.bg ?? C.panel}
        paddingX={S.PAD_X}
        paddingY={S.PAD_Y}
        rowGap={S.ROW}
      >
        {children}
      </Box>
    )

    // A line with something at the left and something at the right edge.
    const split = (key: string, left: RenderChildren, right: RenderChildren) => (
      <Box key={key} flexDirection="row" justifyContent="space-between" columnGap={1}>
        <Box flexShrink={1}>{left}</Box>
        {right}
      </Box>
    )

    const sectionTitle = (key: string, title: string, right: string) =>
      split(
        key,
        <Text weight="semibold" size="heading" color={C.text} wrap="wrap">
          {title}
        </Text>,
        right ? <Text color={C.muted}>{right}</Text> : null,
      )

    // Every action is this one button: a pane-drawn card, so every card's buttons share height and shape.
    type Look = 'hot' | 'rec' | 'plain'
    const btn = (o: { key: string; text: string; look: Look; onPress: () => Promise<void>; hotkey?: string; label?: string }) => (
      <Button key={o.key} plain label={o.label ?? o.text} {...(o.hotkey ? { hotkey: o.hotkey } : {})} onPress={o.onPress}>
        <Box
          backgroundColor={o.look === 'hot' ? C.amber : C.panel}
          borderStyle="round"
          borderColor={o.look === 'plain' ? C.line : C.amber}
          paddingX={S.BTN_X}
        >
          <Text
            color={o.look === 'hot' ? C.onAmber : o.look === 'rec' ? C.amber : C.text}
            weight={o.look === 'plain' ? 'regular' : 'semibold'}
          >
            {o.text}
          </Text>
        </Box>
      </Button>
    )
    const actions = (key: string, children: RenderChildren[]) => (
      <Box key={key} flexDirection="row" flexWrap="wrap" columnGap={1} rowGap={S.ROW}>
        {children}
      </Box>
    )

    // Every bar: full width of its card, one thickness; parts share the width by `grow`.
    // On the terminal a part also carries its state's symbol (colour never alone).
    const bar = (key: string, parts: { fill: string; grow: number; symbol?: string; ink?: string }[]) => (
      <Box key={key} flexDirection="row" width="100%" height={S.BAR_H} columnGap={SEG_GAP}>
        {parts
          .filter(p => p.grow > 0)
          .map((p, i) => (
            <Box
              key={`${key}-${i}`}
              flexGrow={p.grow}
              flexShrink={1}
              width={0}
              height={S.BAR_H}
              backgroundColor={p.fill}
              justifyContent="center"
            >
              {isTerm && p.symbol ? (
                <Text color={p.ink ?? C.panel} backgroundColor={p.fill}>
                  {p.symbol}
                </Text>
              ) : null}
            </Box>
          ))}
      </Box>
    )

    const errorLine = v.error ? (
      <Box
        key="error"
        backgroundColor={C.redTint}
        borderStyle="round"
        borderColor={C.red}
        paddingX={S.PAD_X}
        paddingY={S.PAD_Y}
      >
        <Text color={C.red} wrap="wrap">
          ✕ дошка не прочиталась: {v.error}
        </Text>
      </Box>
    ) : null
    const hint = (
      <Text key="hint" color={C.muted} wrap="wrap">
        Кнопки лише вставляють текст у поле вводу. Відправляєш ти, Enter.
      </Text>
    )

    // the header strip: title left, freshness right, the verdict under it; the only place with the backdrop
    const header = (verdict: RenderChildren = null) => (
      <Box key="header" flexDirection="column" rowGap={S.ROW}>
        <Box flexDirection="row" justifyContent="space-between" columnGap={1} position="relative" overflow="hidden">
          {Svg ? (
            <Box position="absolute" top={0} left={0}>
              <Svg source={DOTS_SVG} alt="" width={1600} height={56} />
            </Box>
          ) : null}
          <Text color={C.text} weight="bold" size="heading">
            {TITLE}
          </Text>
          <Text color={C.muted}>
            {[v.updated ? `оновлено ${v.updated}` : '', v.isLive ? '● наживо' : ''].filter(Boolean).join(' · ')}
          </Text>
        </Box>
        {verdict}
      </Box>
    )

    // Nothing read yet
    if (!d) {
      return page([
        header(),
        errorLine ?? (
          <Text key="reading" color={C.muted}>
            Читаю дошку…
          </Text>
        ),
        v.error ? (
          <Text key="check" color={C.muted} wrap="wrap">
            Перевір у терміналі: board digest --json
          </Text>
        ) : null,
      ])
    }

    const tasks = tasksOf(d, v.tasks)
    const multi = tasks.length > 1
    const nWait = waitingCount(d)
    const states = new Map(d.work.map(w => [`${w.task}/${w.chunk}`, chunkState(w, d)]))
    const stateOf = (w: WorkRow) => states.get(`${w.task}/${w.chunk}`) ?? STATE.idle
    const nWork = d.work.filter(w => stateOf(w) === STATE.working).length
    const nSilent = d.work.filter(w => stateOf(w) === STATE.silent).length
    const nDone = d.work.filter(w => stateOf(w) === STATE.done).length

    const isEmpty = nWait === 0 && tasks.length === 0 && d.goals.length === 0 && d.auto_closed.length === 0

    // ---------- empty state: one card ----------
    if (isEmpty) {
      return page([
        header(
          <Text key="calm" weight="semibold" size="heading" color={C.green}>
            ✓ Усе спокійно: задач немає
          </Text>,
        ),
        errorLine,
        panel('card', [
          <Box key="say" flexDirection="column">
            <Text color={C.text} wrap="wrap">
              Тут з'являться питання до тебе і хід роботи, коли даси задачу.
            </Text>
            <Text color={C.muted} wrap="wrap">
              Напиши задачу в чат і назви папку: web, shop або іншу.
            </Text>
          </Box>,
          actions('card-actions', [
            btn({ key: 'example', text: 'Вставити приклад задачі', look: 'hot', onPress: () => fill($, EXAMPLE_TASK) }),
          ]),
        ]),
        <Text key="later" color={C.muted} wrap="wrap">
          Довгі цілі й хронологія подій теж з'являться тут самі, коли щось почнеться.
        </Text>,
        hint,
      ])
    }

    const items = waitItems(d, tasks)
    const oldest = items[0]
    const longest = oldest ? since(oldest.at, now) : ''

    // ---------- 1. verdict line ----------
    const nAnswer = items.filter(i => i.kind === 'question').length
    const nApprove = items.length - nAnswer
    const verdictText =
      nWait > 0
        ? [
            `▲ ${nWait} ${plural(nWait, 'чекає', 'чекають', 'чекають')} на тебе`,
            nAnswer > 0 ? `відповісти ${nAnswer}` : '',
            nApprove > 0 ? `схвалити ${nApprove}` : '',
            longest && longest !== 'щойно' ? `найдовше ${longest}` : '',
          ]
            .filter(Boolean)
            .join(' · ')
        : '✓ Нічого не чекає'
    const verdict = (
      <Text key="verdict" weight="semibold" size="heading" color={nWait > 0 ? C.amber : C.green} wrap="wrap">
        {verdictText}
      </Text>
    )

    // ---------- 2. four counters: equal tiles, card padding, one row wide, two by two narrow ----------
    const tileW = isWide ? Math.floor((inner - 3 * S.GAP) / 4) : Math.floor((inner - S.GAP) / 2)
    const tile = (key: string, n: number, label: string, color: string, tint: string) => (
      <Box
        key={key}
        flexDirection="column"
        width={tileW}
        backgroundColor={tint}
        borderStyle="round"
        borderColor={color}
        paddingX={S.PAD_X}
        paddingY={S.PAD_Y}
      >
        <Text color={color} weight="bold" size="title" tabular>
          {String(n)}
        </Text>
        <Text color={C.text} wrap="wrap">
          {label}
        </Text>
      </Box>
    )
    const counters = (
      <Box key="counters" flexDirection="row" flexWrap="wrap" alignItems="stretch" columnGap={S.GAP} rowGap={S.GAP}>
        {tile('n-wait', nWait, '▲ Чекає на тебе', C.amber, C.amberTint)}
        {tile('n-work', nWork, '● Працює', C.blue, C.blueTint)}
        {tile('n-silent', nSilent, '■ Мовчить', C.red, C.redTint)}
        {tile('n-done', nDone, '✓ Готово', C.green, C.greenTint)}
      </Box>
    )

    // A glance for a minimized desktop widget: clicks may not reach it.
    if (isWidget) return page([verdict, counters, errorLine])

    const prefix = (task: string) => (multi ? `${task} ` : '')
    const taskTitle = (slug: string) => tasks.find(t => t.slug === slug)?.title ?? slug

    const chip = (key: string, text: string, color: string, tint: string) => (
      <Text key={key} color={color} backgroundColor={tint} weight="semibold">
        {` ${text} `}
      </Text>
    )
    const folderChip = (key: string, folder: string) => chip(key, folder, folderColor(folder), C.panel)

    // ---------- 3. waiting cards: meta / body / actions, ROW apart ----------
    const firstQuestion = items.find(i => i.kind === 'question')
    const card = (it: WaitItem, isFirst: boolean, meta: RenderChildren[], body: RenderChildren[], acts: RenderChildren[]) => {
      const kind =
        it.kind === 'question'
          ? chip(`k-${it.key}`, '▲ Питання', C.amber, C.amberTint)
          : it.kind === 'brief'
            ? chip(`k-${it.key}`, '◆ План на схвалення', C.violet, C.violetTint)
            : chip(`k-${it.key}`, '◎ Довга ціль', C.amber, C.amberTint)
      const age = since(it.at, now)
      return panel(
        `card-${it.key}`,
        [
          <Box key="meta" flexDirection="column">
            <Box flexDirection="row" flexWrap="wrap" columnGap={1}>
              {kind}
              {folderChip(`f-${it.key}`, it.folder)}
              {age ? <Text color={C.muted}>{age === 'щойно' ? 'щойно' : `чекає ${age}`}</Text> : null}
            </Box>
            {meta}
          </Box>,
          <Box key="body" flexDirection="column">
            {body}
          </Box>,
          actions('actions', acts),
        ],
        isFirst ? { border: C.amber, isBold: true } : {},
      )
    }

    const questionCard = (it: Extract<WaitItem, { kind: 'question' }>, isFirst: boolean) => {
      const q = it.q
      const k = `${q.task}/${q.id}`
      const isOpen = ui.shownContext.includes(k)
      const all = orderedOptions(q)
      const options = all.slice(0, MAX_OPTIONS)
      const hot = it === firstQuestion && focused
      return card(
        it,
        isFirst,
        [
          <Text key="where" color={C.muted} wrap="wrap">
            {[taskTitle(q.task), q.chunk ?? '', q.gate ? 'потрібне твоє «так»' : ''].filter(Boolean).join(' · ')}
          </Text>,
        ],
        [
          <Text key="question" weight="semibold" color={C.text} wrap="wrap">
            {q.id}. {q.question}
          </Text>,
          isOpen && q.context ? (
            <Text key="context" color={C.muted} wrap="wrap">
              {q.context}
            </Text>
          ) : null,
          q.recommended && q.why ? (
            <Text key="why" color={C.muted} wrap="wrap">
              ★ раджу «{q.recommended}»: {q.why}
            </Text>
          ) : null,
          all.length > MAX_OPTIONS ? (
            <Text key="more" color={C.muted} wrap="wrap">
              Ще {all.length - MAX_OPTIONS} {plural(all.length - MAX_OPTIONS, 'варіант', 'варіанти', 'варіантів')}:{' '}
              {all.slice(MAX_OPTIONS).join(', ')}. Їх можна вписати через «своя відповідь».
            </Text>
          ) : null,
        ],
        [
          ...options.map((o, i) => {
            const isRec = q.recommended === o
            return btn({
              key: `opt-${q.task}-${q.id}-${i + 1}`,
              text: `${i + 1} · ${o}${isRec ? ' ★ раджу' : ''}`,
              look: isRec ? (isFirst ? 'hot' : 'rec') : 'plain',
              onPress: () => fill($, `${prefix(q.task)}${q.id}: ${o}`),
              hotkey: hot ? String(i + 1) : undefined,
            })
          }),
          btn({
            key: `own-${q.task}-${q.id}`,
            text: 'своя відповідь',
            look: 'plain',
            onPress: () => fill($, `${prefix(q.task)}${q.id}: `),
          }),
          q.context
            ? btn({
                key: `ctx-${q.task}-${q.id}`,
                text: isOpen ? 'сховати контекст ▴' : 'контекст ▾',
                look: 'plain',
                onPress: () => toggleContext($, k),
              })
            : null,
        ],
      )
    }

    const briefCard = (it: Extract<WaitItem, { kind: 'brief' }>, isFirst: boolean) =>
      card(
        it,
        isFirst,
        [],
        [
          <Text key="what" weight="semibold" color={C.text} wrap="wrap">
            {it.list.length} {plural(it.list.length, 'бриф чекає', 'брифи чекають', 'брифів чекають')} затвердження ·{' '}
            {taskTitle(it.task)}
          </Text>,
          ...it.list.map(b => (
            <Text key={`bs-${it.task}-${b.chunk}`} color={C.text} wrap="wrap">
              ◆ {b.subject || b.chunk}
            </Text>
          )),
        ],
        [
          btn({
            key: `brief-yes-${it.task}`,
            text: 'так на брифи',
            look: isFirst ? 'hot' : 'rec',
            onPress: () => fill($, `${prefix(it.task)}так на брифи`),
          }),
          btn({
            key: `brief-own-${it.task}`,
            text: 'своя відповідь',
            look: 'plain',
            onPress: () => fill($, `${prefix(it.task)}брифи: `),
          }),
        ],
      )

    const goalCard = (it: Extract<WaitItem, { kind: 'goal' }>, isFirst: boolean) =>
      card(
        it,
        isFirst,
        [
          <Text key="slug" color={C.muted} wrap="wrap">
            {it.g.slug}
          </Text>,
        ],
        [
          <Text key="waits" weight="semibold" color={C.text} wrap="wrap">
            {it.g.waits_for || 'чекає твого рішення'}
          </Text>,
        ],
        [
          btn({ key: `goal-yes-${it.g.slug}`, text: 'так', look: isFirst ? 'hot' : 'rec', onPress: () => fill($, `ціль ${it.g.slug}: так`) }),
          btn({ key: `goal-own-${it.g.slug}`, text: 'своя відповідь', look: 'plain', onPress: () => fill($, `ціль ${it.g.slug}: `) }),
        ],
      )

    const column = (key: string, children: RenderChildren[], width?: number) => (
      <Box key={key} flexDirection="column" rowGap={S.GAP} {...(width !== undefined ? { width } : {})}>
        {children}
      </Box>
    )

    const waitingBlock =
      items.length > 0
        ? column('waiting', [
            sectionTitle('waiting-title', 'Чекає на тебе, найдовше згори', String(items.length)),
            ...items.map((it, i) =>
              it.kind === 'question'
                ? questionCard(it, i === 0)
                : it.kind === 'brief'
                  ? briefCard(it, i === 0)
                  : goalCard(it, i === 0),
            ),
          ])
        : column('waiting', [
            sectionTitle('waiting-title', 'Чекає на тебе', ''),
            panel('nothing', [
              <Text key="ok" color={C.green} wrap="wrap">
                ✓ Нічого не чекає: усе вирішено.
              </Text>,
            ]),
          ])

    // ---------- 4. lanes per folder ----------
    const nDoneOf = (rows: WorkRow[]) => rows.filter(w => stateOf(w) === STATE.done).length
    const taskBar = (key: string, rows: WorkRow[]) =>
      bar(
        key,
        rows.map(w => {
          const s = stateOf(w)
          return { fill: s.fill, grow: 1, symbol: s.symbol, ink: s === STATE.idle ? C.text : C.panel }
        }),
      )

    const chunkRow = (w: WorkRow) => {
      const s = stateOf(w)
      const t = s.timed ? since(parseTs(w.updated), now) : ''
      return split(
        `c-${w.task}-${w.chunk}`,
        <Text wrap="wrap" color={s === STATE.done ? C.muted : C.text}>
          {w.subject || w.chunk}
        </Text>,
        <Text color={s.color}>{[s.symbol, s.word, t].filter(Boolean).join(' ')}</Text>,
      )
    }

    const taskBlock = (t: TaskInfo) => {
      const rows = d.work.filter(w => w.task === t.slug)
      return (
        <Box key={`t-${t.slug}`} flexDirection="column" rowGap={S.ROW}>
          {split(
            'head',
            <Text weight="semibold" color={C.text} wrap="wrap">
              {t.title}
            </Text>,
            rows.length > 0 ? (
              <Text color={C.muted}>
                {nDoneOf(rows)} з {rows.length} готово
              </Text>
            ) : null,
          )}
          {rows.length > 0 ? (
            [
              taskBar(`bar-${t.slug}`, rows),
              <Box key="rows" flexDirection="column">
                {rows.map(chunkRow)}
              </Box>,
            ]
          ) : (
            <Text color={C.muted} wrap="wrap">
              ○ Частин ще немає: головна сесія пише план.
            </Text>
          )}
        </Box>
      )
    }

    const folders: { name: string; list: TaskInfo[] }[] = []
    for (const t of tasks) {
      const name = folderName(t.folder)
      const f = folders.find(x => x.name === name)
      if (f) f.list.push(t)
      else folders.push({ name, list: [t] })
    }

    // The same card as every other container; the folder colour is its left edge,
    // a bar one cell wide that takes one cell of the left padding, so the text edge stays at PAD_X.
    const lane = (f: { name: string; list: TaskInfo[] }) => {
      const color = folderColor(f.name)
      return (
        <Box
          key={`lane-${f.name}`}
          flexDirection="row"
          borderStyle="round"
          borderColor={C.line}
          backgroundColor={C.panel}
          overflow="hidden"
        >
          <Box key="edge" width={1} backgroundColor={color} />
          <Box
            key={`lane-body-${f.name}`}
            flexDirection="column"
            flexGrow={1}
            flexShrink={1}
            paddingLeft={S.PAD_X - 1}
            paddingRight={S.PAD_X}
            paddingY={S.PAD_Y}
            rowGap={S.ROW}
          >
            {split(
              'folder',
              <Text color={color} weight="bold">
                ▌{f.name}
              </Text>,
              <Text color={C.muted}>
                {f.list.length} {plural(f.list.length, 'задача', 'задачі', 'задач')}
              </Text>,
            )}
            {f.list.map(taskBlock)}
          </Box>
        </Box>
      )
    }

    // long goals under the lanes: the same rows as a task (title/state, meta/progress, bar)
    const goalRow = (g: Goal) => {
      const s = GOAL_STATE[g.status ?? ''] ?? { ...STATE.idle, word: g.status ?? 'невідомо' }
      const m = /^\s*(\d+)\s*\/\s*(\d+)\s*$/.exec(g.progress ?? '')
      const pct = m && Number(m[2]) > 0 ? Math.min(100, Math.round((Number(m[1]) / Number(m[2])) * 100)) : null
      const meta = [
        g.folder ? folderName(g.folder) : '',
        g.stage ? `етап ${g.stage}` : '',
        g.cadence ? (CADENCE[g.cadence] ?? g.cadence) : '',
      ]
        .filter(Boolean)
        .join(' · ')
      const progress = m && pct !== null ? `прогрес ${m[1]} з ${m[2]} · ${pct}%` : g.progress ? `прогрес: ${g.progress}` : ''
      return (
        <Box key={`g-${g.slug}`} flexDirection="column" rowGap={S.ROW}>
          <Box key="lines" flexDirection="column">
            {split(
              'head',
              <Text color={C.text} weight="semibold" wrap="wrap">
                {g.slug}
              </Text>,
              <Text color={s.color}>
                {s.symbol} {s.word}
              </Text>,
            )}
            {meta || progress
              ? split(
                  'meta',
                  <Text color={C.muted} wrap="wrap">
                    {meta}
                  </Text>,
                  progress ? <Text color={C.muted}>{progress}</Text> : null,
                )
              : null}
          </Box>
          {pct !== null
            ? bar(`gbar-${g.slug}`, [
                { fill: s.fill, grow: pct },
                { fill: C.idleFill, grow: 100 - pct },
              ])
            : null}
        </Box>
      )
    }

    const workBlock = column('work', [
      sectionTitle(
        'work-title',
        'Робота по папках',
        folders.length > 0 ? `${folders.length} ${plural(folders.length, 'папка', 'папки', 'папок')}` : '',
      ),
      ...(folders.length > 0
        ? folders.map(lane)
        : [
            panel('no-work', [
              <Text key="none" color={C.muted} wrap="wrap">
                ○ Відкритих задач немає.
              </Text>,
            ]),
          ]),
      d.goals.length > 0 ? sectionTitle('goals-title', 'Довгі цілі', String(d.goals.length)) : null,
      d.goals.length > 0 ? panel('goals', d.goals.map(goalRow)) : null,
    ])

    // ---------- 5. bottom: one card per toggle, title left, count and switch right ----------
    const handledRow = (q: Question) => (
      <Box key={`a-${q.task}-${q.id}`} flexDirection="column" rowGap={S.ROW}>
        <Box key="lines" flexDirection="column">
          <Text color={C.text} wrap="wrap">
            {q.id}. {q.question} → {q.answer ?? '—'}
          </Text>
          {q.why ? (
            <Text color={C.muted} wrap="wrap">
              {q.why}
            </Text>
          ) : null}
        </Box>
        {actions('acts', [
          btn({ key: `ok-${q.task}-${q.id}`, text: 'ок', look: 'plain', onPress: () => fill($, `${q.task} ${q.id}: ок`) }),
          btn({
            key: `chg-${q.task}-${q.id}`,
            text: 'змінити',
            look: 'plain',
            onPress: () => fill($, `${q.task} ${q.id}: змінити на `),
          }),
        ])}
      </Box>
    )

    const events = d.events.slice(0, MAX_EVENTS)
    const days: { day: string; list: BoardEvent[] }[] = []
    for (const ev of events) {
      const day = dayOf(ev.ts)
      const last = days[days.length - 1]
      if (last && last.day === day) last.list.push(ev)
      else days.push({ day, list: [ev] })
    }

    const toggle = (key: string, title: string, right: string, onPress: () => Promise<void>, open: RenderChildren[] | null) =>
      panel(`${key}-card`, [
        split(
          'row',
          <Text color={C.text} weight="semibold">
            {title}
          </Text>,
          btn({ key, text: right, label: `${title}: ${right}`, look: 'plain', onPress }),
        ),
        ...(open ?? []),
      ])

    const bottom = column('bottom', [
      d.auto_closed.length > 0
        ? toggle(
            'handled',
            'Вирішено без тебе',
            `${d.auto_closed.length} · ${ui.showHandled ? 'згорнути ▴' : 'переглянути ▾'}`,
            () => toggleUi($, 'showHandled'),
            ui.showHandled ? d.auto_closed.map(handledRow) : null,
          )
        : null,
      events.length > 0
        ? toggle(
            'timeline',
            'Хронологія',
            `${events.length} ${plural(events.length, 'подія', 'події', 'подій')} ${ui.showTimeline ? '▴' : '▾'}`,
            () => toggleUi($, 'showTimeline'),
            ui.showTimeline
              ? days.map(g => (
                  <Box key={`day-${g.day}`} flexDirection="column">
                    <Text color={C.muted} weight="semibold">
                      {g.day}
                    </Text>
                    {g.list.map((ev, i) => (
                      <Text key={`ev-${g.day}-${i}`} color={C.text} wrap="wrap">
                        <Text color={C.muted}>{timeOf(ev.ts)}</Text> {multi && ev.task ? `${ev.task}: ` : ''}
                        {eventText(ev)}
                      </Text>
                    ))}
                  </Box>
                ))
              : null,
          )
        : null,
    ])

    // ---------- layout: two columns when wide, else one column in the same order ----------
    const leftW = Math.floor((inner - S.GAP) * 0.56)
    const rightW = inner - S.GAP - leftW
    const body = isWide ? (
      <Box key="columns" flexDirection="row" alignItems="flex-start" columnGap={S.GAP}>
        {column('left', [waitingBlock], leftW)}
        {column('right', [workBlock], rightW)}
      </Box>
    ) : (
      column('column', [waitingBlock, workBlock])
    )

    return page([header(verdict), errorLine, counters, body, d.auto_closed.length > 0 || events.length > 0 ? bottom : null, hint])
  })
}
