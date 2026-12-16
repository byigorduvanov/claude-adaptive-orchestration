export type Question = {
  id: string
  task: string
  ts?: string
  chunk?: string
  question: string
  context?: string
  options: string[]
  recommended?: string | null
  why?: string
  answer?: string | null
  gate?: boolean
}
export type Brief = { task: string; chunk: string; subject?: string | null }
export type WorkRow = {
  task: string
  chunk: string
  subject?: string | null
  status: string
  owner?: string | null
  // when the chunk's status last changed (ISO, board local time); older boards omit it
  updated?: string | null
}
export type Goal = {
  slug: string
  stage?: string
  status?: string
  progress?: string
  cadence?: string
  note?: string
  folder?: string
  updated?: string
}
export type GoalWaiting = { slug: string; waits_for?: string; goal_file?: string }
export type Stalled = { task: string; chunk: string; owner?: string | null }
export type BoardEvent = { ts?: string; who?: string; kind?: string; text?: string; task?: string }
export type Digest = {
  waiting: Question[]
  briefs: Brief[]
  auto_closed: Question[]
  work: WorkRow[]
  goals: Goal[]
  goals_waiting: GoalWaiting[]
  stalled: Stalled[]
  events: BoardEvent[]
}
export type TaskInfo = { slug: string; title: string; folder: string }
export type BoardView = {
  digest: Digest | null
  // open tasks (title, folder) from `board task list --json`
  tasks: TaskInfo[]
  error: string | null
  // "HH:MM" of the last good read
  updated: string | null
  // true while the 10 s refresh runs (the pane is open or the folder is Claude-AI)
  isLive: boolean
}
export type PaneUi = {
  // keys "<task>/<id>" whose context is shown
  shownContext: string[]
  showTimeline: boolean
  // "Вирішено без тебе" is collapsed until opened
  showHandled: boolean
}

declare module 'claude-code' {
  interface PluginState {
    'board-pane': { view: Shaped<BoardView>; ui: Shaped<PaneUi> }
  }
}
