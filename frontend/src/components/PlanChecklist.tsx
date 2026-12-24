import type { PlanStep } from '../api/types'
import { AGENT_LABELS } from './labels'

function Icon({ status }: { status: PlanStep['status'] }) {
  const base = 'grid size-5 shrink-0 place-items-center rounded-full text-[11px] text-white'
  switch (status) {
    case 'done':
      return <span className={`${base} bg-emerald-500`}>✓</span>
    case 'failed':
      return <span className={`${base} bg-rose-500`}>✕</span>
    case 'skipped':
      return <span className={`${base} bg-slate-300`}>–</span>
    case 'running':
      return (
        <span className="size-5 shrink-0 animate-spin rounded-full border-2 border-indigo-200 border-t-indigo-600" />
      )
    default:
      return <span className="size-5 shrink-0 rounded-full border-2 border-slate-300 bg-white" />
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
      <p className="text-sm text-slate-500">
        {planning ? 'The supervisor is planning…' : 'No plan recorded for this run.'}
      </p>
    )
  return (
    <ol className="space-y-3" aria-label="Plan">
      {plan.map((step) => (
        <li key={step.id} className="flex gap-3" aria-current={step.status === 'running' ? 'step' : undefined}>
          {awaiting && step.status === 'running' ? (
            <span className="grid size-5 shrink-0 place-items-center rounded-full bg-violet-600 text-[10px] text-white" aria-label="waiting for approval">
              ⏸
            </span>
          ) : (
            <Icon status={step.status} />
          )}
          <div className="min-w-0 flex-1">
            <div className="flex items-baseline justify-between gap-2">
              <span
                className={`text-sm font-medium ${step.status === 'pending' ? 'text-slate-500' : 'text-slate-900'}`}
              >
                {step.title}
              </span>
              {step.attempts > 1 && (
                <span className="text-[11px] text-amber-700">×{step.attempts}</span>
              )}
            </div>
            <p className="text-xs text-slate-400">{AGENT_LABELS[step.worker]}</p>
            {awaiting && step.status === 'running' && (
              <p className="text-xs font-medium text-violet-800">Waiting for your approval</p>
            )}
            {step.summary && (
              <p className={`text-xs break-words ${step.status === 'failed' ? 'text-rose-600' : 'text-slate-500'}`}>
                {step.summary}
              </p>
            )}
          </div>
        </li>
      ))}
    </ol>
  )
}
