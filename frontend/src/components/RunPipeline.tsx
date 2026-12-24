import { Check, CirclePause, FileText, Minus, X } from 'lucide-react'
import type { ReactNode } from 'react'
import type { PlanStep } from '../api/types'
import { AgentIcon } from './AgentIcon'
import { agentLabel } from './labels'

type NodeState = PlanStep['status'] | 'waiting'

const STATE: Record<NodeState, { label: string; box: string; text: string }> = {
  pending: { label: 'Queued', box: 'border-line bg-surface opacity-60', text: 'text-faint' },
  running: {
    label: 'Running',
    box: 'border-cyan-400/60 bg-cyan-400/5 shadow-[0_0_24px_-6px_rgb(34_211_238/0.55)]',
    text: 'text-cyan-ink',
  },
  waiting: {
    label: 'Your approval',
    box: 'border-amber-400/60 bg-amber-400/5 shadow-[0_0_24px_-6px_rgb(251_191_36/0.5)]',
    text: 'text-amber-300',
  },
  done: { label: 'Completed', box: 'border-line-strong bg-raised', text: 'text-emerald-300' },
  failed: { label: 'Failed', box: 'border-rose-400/50 bg-rose-400/5', text: 'text-rose-300' },
  skipped: { label: 'Skipped', box: 'border-dashed border-line-strong bg-surface', text: 'text-faint' },
}

function Mark({ state }: { state: NodeState }) {
  if (state === 'done') return <Check className="size-3" aria-hidden />
  if (state === 'failed') return <X className="size-3" aria-hidden />
  if (state === 'skipped') return <Minus className="size-3" aria-hidden />
  if (state === 'waiting') return <CirclePause className="size-3" aria-hidden />
  return <span aria-hidden className={`size-1.5 rounded-full bg-current ${state === 'running' ? 'animate-pulse' : ''}`} />
}

function PipelineNode({ icon, title, state, loops = 1, last = false }: {
  icon: ReactNode
  title: string
  state: NodeState
  loops?: number
  last?: boolean
}) {
  const s = STATE[state]
  return (
    <li className={`flex items-center ${last ? '' : 'flex-1'}`} aria-current={state === 'running' || state === 'waiting' ? 'step' : undefined}>
      <div className={`w-29 shrink-0 space-y-2 rounded-xl border p-2.5 transition-all duration-300 ${s.box}`}>
        {icon}
        <div className="min-w-0">
          <p className="truncate text-xs font-medium text-ink">{title}</p>
          <p className={`mt-0.5 flex items-center gap-1 text-[11px] whitespace-nowrap ${s.text}`}>
            <Mark state={state} />
            {s.label}
            {loops > 1 && (
              <span className="text-faint" title={`Ran ${loops} times`}>
                ×{loops}
              </span>
            )}
          </p>
        </div>
      </div>
      {!last && (
        <span
          aria-hidden
          className={`h-px min-w-2.5 flex-1 transition-colors duration-500 ${
            state === 'done' ? 'bg-gradient-to-r from-accent to-cyan-500' : 'bg-line-strong'
          }`}
        />
      )}
    </li>
  )
}

/** The run as a chain of agents: who has finished, who is working, and where approval is needed. */
export function RunPipeline({ plan, active, awaiting, hasResult }: {
  plan: PlanStep[]
  active: boolean
  awaiting: boolean
  hasResult: boolean
}) {
  const planned = plan.length > 0
  const settled = plan.filter((s) => s.status !== 'pending' && s.status !== 'running').length
  const percent = planned ? Math.round((settled / plan.length) * 100) : 0
  return (
    <section aria-label="Agent pipeline" className="card overflow-hidden">
      <div className="flex items-center gap-4 px-5 pt-4">
        <h2 className="text-sm font-semibold text-ink">Agent pipeline</h2>
        <div
          role="progressbar"
          aria-label="Steps finished"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          className="h-1.5 flex-1 overflow-hidden rounded-full bg-raised"
        >
          <div
            className="h-full rounded-full bg-gradient-to-r from-accent-strong to-cyan-500 transition-[width] duration-700"
            style={{ width: `${percent}%` }}
          />
        </div>
        <span className="text-xs text-muted tabular-nums">
          {planned ? `${settled} of ${plan.length} steps` : active ? 'Planning…' : 'No plan'}
        </span>
      </div>
      <ol className="flex overflow-x-auto px-5 py-4">
        <PipelineNode
          icon={<AgentIcon agent="planner" size="sm" />}
          title="Planner"
          state={planned ? 'done' : active ? 'running' : 'skipped'}
        />
        {plan.map((s) => (
          <PipelineNode
            key={s.id}
            icon={<AgentIcon agent={s.worker} size="sm" />}
            title={agentLabel(s.worker)}
            state={awaiting && s.status === 'running' ? 'waiting' : s.status}
            loops={s.attempts}
          />
        ))}
        <PipelineNode
          last
          icon={
            <span aria-hidden className="grid size-7 shrink-0 place-items-center rounded-lg bg-accent/15 text-accent-ink">
              <FileText className="size-3.5" />
            </span>
          }
          title="Result"
          state={hasResult ? 'done' : active || awaiting ? 'pending' : 'skipped'}
        />
      </ol>
    </section>
  )
}
