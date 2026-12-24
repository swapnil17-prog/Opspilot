import type { RunStatus, StepStatus } from '../api/types'

const STYLES: Record<RunStatus | StepStatus, string> = {
  queued: 'bg-slate-100 text-slate-700 ring-slate-200',
  running: 'bg-amber-50 text-amber-800 ring-amber-200',
  succeeded: 'bg-emerald-50 text-emerald-800 ring-emerald-200',
  failed: 'bg-rose-50 text-rose-800 ring-rose-200',
  budget_exceeded: 'bg-orange-50 text-orange-800 ring-orange-200',
  awaiting_approval: 'bg-violet-50 text-violet-800 ring-violet-200',
  waiting: 'bg-violet-50 text-violet-800 ring-violet-200',
}

const LABELS: Partial<Record<RunStatus | StepStatus, string>> = {
  budget_exceeded: 'budget exceeded',
  awaiting_approval: 'needs your approval',
}

export function StatusBadge({ status }: { status: RunStatus | StepStatus | null }) {
  if (!status) return null
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${STYLES[status]}`}
    >
      {status === 'running' && (
        <span className="size-1.5 animate-pulse rounded-full bg-amber-500" aria-hidden />
      )}
      {status === 'budget_exceeded' && <span aria-hidden>$</span>}
      {status === 'awaiting_approval' && <span aria-hidden>⏸</span>}
      {LABELS[status] ?? status}
    </span>
  )
}
