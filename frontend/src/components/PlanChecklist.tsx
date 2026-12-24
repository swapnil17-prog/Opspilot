import { Check, CirclePause, LoaderCircle, Minus, X } from 'lucide-react'
import type { PlanStep } from '../api/types'
import { AGENT_LABELS } from './labels'

function Icon({ status }: { status: PlanStep['status'] }) {
  const base = 'grid size-5 shrink-0 place-items-center rounded-full'
  switch (status) {
    case 'done':
      return <span className={`${base} bg-emerald-400/15 text-emerald-300`}><Check className="size-3" aria-label="done" /></span>
    case 'failed':
      return <span className={`${base} bg-rose-400/15 text-rose-300`}><X className="size-3" aria-label="failed" /></span>
    case 'skipped':
      return <span className={`${base} bg-raised text-faint`}><Minus className="size-3" aria-label="skipped" /></span>
    case 'running':
      return <LoaderCircle className="size-5 shrink-0 animate-spin text-cyan-ink" aria-label="running" />
    default:
      return <span className="size-5 shrink-0 rounded-full border-2 border-line-strong" />
  }
}

export function PlanChecklist({
  plan,
  planning,
  awaiting = false,
}: {
  plan: PlanStep[]
  planning: boolean
  awaiting?: boolean
}) {
  if (plan.length === 0)
    return (
      <p className="text-sm text-muted">
        {planning ? 'The supervisor is planning…' : 'No plan recorded for this run.'}
      </p>
    )
  return (
    <ol className="space-y-3" aria-label="Plan">
      {plan.map((step) => (
        <li key={step.id} className="flex gap-3" aria-current={step.status === 'running' ? 'step' : undefined}>
          {awaiting && step.status === 'running' ? (
            <CirclePause className="size-5 shrink-0 text-amber-300" aria-label="waiting for approval" />
          ) : (
            <Icon status={step.status} />
          )}
          <div className="min-w-0 flex-1">
            <div className="flex items-baseline justify-between gap-2">
              <span
                className={`text-sm font-medium ${step.status === 'pending' ? 'text-muted' : 'text-ink'}`}
              >
                {step.title}
              </span>
              {step.attempts > 1 && (
                <span className="text-[11px] text-amber-300">×{step.attempts}</span>
              )}
            </div>
            <p className="text-xs text-faint">{AGENT_LABELS[step.worker]}</p>
            {awaiting && step.status === 'running' && (
              <p className="text-xs font-medium text-amber-300">Waiting for your approval</p>
            )}
            {step.summary && (
              <p className={`text-xs break-words ${step.status === 'failed' ? 'text-rose-300' : 'text-muted'}`}>
                {step.summary}
              </p>
            )}
          </div>
        </li>
      ))}
    </ol>
  )
}
