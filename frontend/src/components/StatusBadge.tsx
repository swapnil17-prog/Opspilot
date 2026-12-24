import { CircleCheck, CircleDashed, CircleDollarSign, CirclePause, CircleX, LoaderCircle, type LucideIcon } from 'lucide-react'
import type { RunStatus, StepStatus } from '../api/types'

const WAITING = { label: 'Needs approval', icon: CirclePause, cls: 'bg-amber-400/10 text-amber-300 ring-amber-400/30' }

const STATUS: Record<RunStatus | StepStatus, { label: string; icon: LucideIcon; cls: string }> = {
  queued: { label: 'Queued', icon: CircleDashed, cls: 'bg-raised text-ink-2 ring-line-strong' },
  running: { label: 'Running', icon: LoaderCircle, cls: 'bg-cyan-400/10 text-cyan-ink ring-cyan-400/30' },
  succeeded: { label: 'Completed', icon: CircleCheck, cls: 'bg-emerald-400/10 text-emerald-300 ring-emerald-400/30' },
  failed: { label: 'Failed', icon: CircleX, cls: 'bg-rose-400/10 text-rose-300 ring-rose-400/30' },
  budget_exceeded: { label: 'Over budget', icon: CircleDollarSign, cls: 'bg-orange-400/10 text-orange-300 ring-orange-400/30' },
  awaiting_approval: WAITING,
  waiting: WAITING,
}

export function StatusBadge({ status }: { status: RunStatus | StepStatus | null }) {
  if (!status) return null
  const { label, icon: Icon, cls } = STATUS[status]
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1 rounded-full py-0.5 pr-2 pl-1.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset ${cls}`}
    >
      <Icon className={`size-3.5 ${status === 'running' ? 'animate-spin' : ''}`} aria-hidden />
      {label}
    </span>
  )
}
