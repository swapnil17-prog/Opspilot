import { useEffect, useState, type ReactNode } from 'react'
import { formatTokens } from '../api/observability'
import type { Run } from '../api/types'
import { BudgetMeter } from './BudgetMeter'

function duration(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000))
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`
}

function Elapsed({ run, running }: { run: Run; running: boolean }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [running])
  if (!run.started_at) return '—'
  if (run.finished_at) return duration(Date.parse(run.finished_at) - Date.parse(run.started_at))
  return running ? duration(now - Date.parse(run.started_at)) : 'Paused'
}

function Stat({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="mt-0.5 text-lg font-semibold text-ink tabular-nums">{children}</dd>
    </div>
  )
}

/** Spend, tokens and time for one run. */
export function RunStats({ run, spend, running, exceeded }: {
  run: Run
  spend: { cost: number; budget: number; tokens: number }
  running: boolean
  exceeded: boolean
}) {
  return (
    <div className="card grid gap-x-8 gap-y-4 px-5 py-4 sm:grid-cols-[minmax(14rem,2fr)_1fr_1fr] sm:items-center">
      <BudgetMeter cost={spend.cost} budget={spend.budget} exceeded={exceeded} />
      <dl className="contents">
        <Stat label="Tokens used">{formatTokens(spend.tokens)}</Stat>
        <Stat label="Time, approval wait included">
          <Elapsed run={run} running={running} />
        </Stat>
      </dl>
    </div>
  )
}
