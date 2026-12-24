import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useReducer } from 'react'
import { taskKeys } from './tasks'
import type {
  Critique,
  DocFindings,
  EmailOutcome,
  InboxResult,
  MemorySaved,
  RecalledMemory,
  PlanStep,
  RouteDecision,
  RunStatus,
  Worker,
} from './types'

// Event types published by backend/app/services/task_runner.py
const EVENT_TYPES = [
  'run_status',
  'plan',
  'route',
  'node',
  'activity',
  'research',
  'doc_findings',
  'draft',
  'critique',
  'result',
  'usage',
  'inbox',
  'email',
  'approval',
  'approval_decision',
  'memories',
  'memory_saved',
  'models',
  'error',
  'end',
] as const
type EventType = (typeof EVENT_TYPES)[number]

export interface ActivityItem {
  seq: number
  agent: Worker | 'supervisor'
  message: string
  level?: 'error'
}

export interface RunView {
  status: RunStatus | null
  connected: boolean
  done: boolean
  plan: PlanStep[]
  nextWorker: string | null
  routes: RouteDecision[]
  activity: ActivityItem[]
  research: string | null
  docFindings: DocFindings | null
  drafts: { version: number; markdown: string }[]
  critiques: Critique[]
  result: string | null
  error: string | null
  cost: { cost: number; budget: number; tokens: number } | null
  inbox: InboxResult | null
  memories: RecalledMemory[] | null
  memorySaved: MemorySaved | null
  email: EmailOutcome | null
  pendingApprovalId: string | null
  lastSeq: number
}

const initial: RunView = {
  status: null,
  connected: false,
  done: false,
  plan: [],
  nextWorker: null,
  routes: [],
  activity: [],
  research: null,
  docFindings: null,
  drafts: [],
  critiques: [],
  result: null,
  error: null,
  cost: null,
  inbox: null,
  email: null,
  pendingApprovalId: null,
  memories: null,
  memorySaved: null,
  lastSeq: 0,
}

type Action =
  | { kind: 'reset' }
  | { kind: 'connected'; value: boolean }
  | { kind: 'event'; type: EventType; seq: number; data: Record<string, unknown> }

function reducer(state: RunView, action: Action): RunView {
  if (action.kind === 'reset') return initial
  if (action.kind === 'connected') return { ...state, connected: action.value }

  const { type, seq } = action
  const data = action.data as any
  // EventSource replays from Last-Event-ID on reconnect; ignore anything already applied.
  if (seq <= state.lastSeq && type !== 'end') return state
  const s = { ...state, lastSeq: Math.max(seq, state.lastSeq) }

  switch (type) {
    case 'run_status':
      return { ...s, status: data.status }
    case 'plan':
      return { ...s, plan: data.plan, nextWorker: data.next_worker ?? s.nextWorker }
    case 'route':
      return { ...s, routes: [...s.routes, data], nextWorker: data.to }
    case 'activity':
      return {
        ...s,
        activity: [...s.activity, { seq, agent: data.agent, message: data.message, level: data.level }],
      }
    case 'research':
      return { ...s, research: data.markdown }
    case 'doc_findings':
      return { ...s, docFindings: data }
    case 'draft':
      return { ...s, drafts: [...s.drafts, { version: data.version, markdown: data.markdown }] }
    case 'critique':
      return { ...s, critiques: [...s.critiques, data] }
    case 'result':
      return { ...s, result: data.markdown }
    case 'usage':
      return {
        ...s,
        cost: {
          cost: data.total_cost_usd,
          budget: data.budget_usd,
          tokens: data.prompt_tokens + data.completion_tokens,
        },
      }
    case 'inbox':
      return { ...s, inbox: data }
    case 'email':
      return { ...s, email: data }
    case 'memories':
      return { ...s, memories: data.memories }
    case 'memory_saved':
      return { ...s, memorySaved: data }
    case 'approval':
      return { ...s, pendingApprovalId: data.id }
    case 'approval_decision':
      return { ...s, pendingApprovalId: null }
    case 'error':
      return { ...s, error: data.message }
    case 'end':
      return {
        ...s,
        done: true,
        connected: false,
        nextWorker: null,
        status: data.status === 'finished' ? s.status : data.status,
        error: data.error ?? s.error,
        cost:
          data.cost_usd != null
            ? {
                cost: data.cost_usd,
                budget: data.budget_usd,
                tokens: data.prompt_tokens + data.completion_tokens,
              }
            : s.cost,
      }
    default:
      return s
  }
}
/* eslint-enable @typescript-eslint/no-explicit-any */

/** Subscribe to a run's Server-Sent Events. The server replays history first, so this alone
 * rebuilds the full view whether the run is live or long finished. */
export function useRunEvents(runId: string | undefined, taskId: string): RunView {
  const [view, dispatch] = useReducer(reducer, initial)
  const qc = useQueryClient()

  useEffect(() => {
    if (!runId) return
    dispatch({ kind: 'reset' })
    const source = new EventSource(`/api/runs/${runId}/events`)
    source.onopen = () => dispatch({ kind: 'connected', value: true })
    source.onerror = () => dispatch({ kind: 'connected', value: false }) // browser retries itself

    for (const type of EVENT_TYPES) {
      source.addEventListener(type, (e) => {
        const msg = e as MessageEvent<string>
        // The browser's own connection 'error' event lands here too, without data; onerror handles it.
        if (msg.data === undefined) return
        dispatch({ kind: 'event', type, seq: Number(msg.lastEventId), data: JSON.parse(msg.data) })
        if (type === 'approval' || type === 'approval_decision') {
          void qc.invalidateQueries({ queryKey: ['approvals'] })
          void qc.invalidateQueries({ queryKey: taskKeys.detail(taskId) })
        }
        if (type === 'end') {
          source.close()
          void qc.invalidateQueries({ queryKey: taskKeys.detail(taskId) })
          void qc.invalidateQueries({ queryKey: taskKeys.all, exact: true })
        }
      })
    }
    return () => source.close()
  }, [runId, taskId, qc])

  return view
}
