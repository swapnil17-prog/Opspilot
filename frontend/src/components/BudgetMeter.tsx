import { formatUsd } from '../api/observability'

/** Spend vs budget as a labelled meter. The numbers are always shown, never color alone. */
export function BudgetMeter({
  cost,
  budget,
  exceeded = false,
  compact = false,
}: {
  cost: number
  budget: number
  exceeded?: boolean
  compact?: boolean
}) {
  const ratio = budget > 0 ? cost / budget : 0
  const over = exceeded || ratio > 1
  const pct = Math.min(100, ratio * 100)
  return (
    <div className={compact ? 'w-64' : 'w-full'}>
      <div className="flex items-baseline justify-between gap-2 text-xs whitespace-nowrap">
        <span className="font-medium text-slate-900 tabular-nums">{formatUsd(cost)}</span>
        <span className="text-slate-500 tabular-nums">
          of {formatUsd(budget)} budget
          {over ? <span className="ml-1 font-medium text-orange-800">· over</span> : null}
        </span>
      </div>
      <div
        role="meter"
        aria-label="Spend against budget"
        aria-valuemin={0}
        aria-valuemax={budget}
        aria-valuenow={cost}
        aria-valuetext={`${formatUsd(cost)} of ${formatUsd(budget)}`}
        className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-100"
      >
        <div
          className={`h-full rounded-full ${over ? 'bg-orange-500' : 'bg-blue-600'}`}
          style={{ width: `${Math.max(pct, cost > 0 ? 2 : 0)}%` }}
        />
      </div>
    </div>
  )
}
