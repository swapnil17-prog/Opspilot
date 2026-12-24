import { useState } from 'react'
import { Link } from 'react-router'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { formatTokens, formatUsd, useUsageSummary } from '../api/observability'
import type { UsageBucket } from '../api/types'
import { StatusBadge } from '../components/StatusBadge'
import { agentHex, agentLabel } from '../components/labels'

const RANGES = [7, 30, 90] as const
const SERIES = '#257de0' // single-series charts use categorical slot 1
const AXIS = { fontSize: 11, fill: '#666666' }
const GRID = '#ececec'

/** Fill in days with no spend so the time axis is continuous (bars for gaps are honest zeros). */
function fillDays(buckets: UsageBucket[], days: number): UsageBucket[] {
  const byKey = new Map(buckets.map((b) => [b.key.slice(0, 10), b]))
  const out: UsageBucket[] = []
  const today = new Date()
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate() - i))
    const key = d.toISOString().slice(0, 10)
    out.push(byKey.get(key) ?? { key, cost_usd: 0, prompt_tokens: 0, completion_tokens: 0, calls: 0 })
  }
  return out
}

const shortDate = (key: string) =>
  new Date(`${key}T00:00:00Z`).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })

interface TipProps {
  active?: boolean
  payload?: readonly { payload: UsageBucket }[]
  title: (b: UsageBucket) => string
}

function BucketTip({ active, payload, title }: TipProps) {
  const b = active ? payload?.[0]?.payload : undefined
  if (!b) return null
  return (
    <div className="rounded-md border border-slate-200 bg-white p-2.5 text-xs shadow-lg">
      <p className="mb-1 font-medium text-slate-900">{title(b)}</p>
      <dl className="grid grid-cols-[auto_auto] gap-x-4 gap-y-0.5 tabular-nums">
        <dt className="text-slate-500">Cost</dt>
        <dd className="text-right font-medium text-slate-900">{formatUsd(b.cost_usd)}</dd>
        <dt className="text-slate-500">LLM calls</dt>
        <dd className="text-right">{b.calls}</dd>
        <dt className="text-slate-500">Tokens</dt>
        <dd className="text-right">
          {formatTokens(b.prompt_tokens)} in / {formatTokens(b.completion_tokens)} out
        </dd>
      </dl>
    </div>
  )
}

function Card({ title, children, className = '' }: { title: string; children: React.ReactNode; className?: string }) {
  return (
    <section className={`rounded-lg border border-slate-200 bg-white p-4 ${className}`}>
      <h2 className="mb-3 text-sm font-semibold text-slate-900">{title}</h2>
      {children}
    </section>
  )
}

function Kpi({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <p className="text-xs text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold tracking-tight text-slate-900 tabular-nums">{value}</p>
      {sub && <p className="mt-0.5 text-xs text-slate-500 tabular-nums">{sub}</p>}
    </div>
  )
}

function BucketTable({ rows, label, name }: { rows: UsageBucket[]; label: string; name: (k: string) => string }) {
  return (
    <table className="w-full text-xs tabular-nums">
      <thead>
        <tr className="border-b border-slate-200 text-left text-slate-500">
          <th className="py-1.5 font-medium">{label}</th>
          <th className="py-1.5 text-right font-medium">Calls</th>
          <th className="py-1.5 text-right font-medium">Tokens in</th>
          <th className="py-1.5 text-right font-medium">Tokens out</th>
          <th className="py-1.5 text-right font-medium">Cost</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((b) => (
          <tr key={b.key} className="border-b border-slate-50">
            <td className="py-1.5 text-slate-800">{name(b.key)}</td>
            <td className="py-1.5 text-right">{b.calls}</td>
            <td className="py-1.5 text-right">{formatTokens(b.prompt_tokens)}</td>
            <td className="py-1.5 text-right">{formatTokens(b.completion_tokens)}</td>
            <td className="py-1.5 text-right font-medium text-slate-900">{formatUsd(b.cost_usd)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** Usage dashboard: spend over time, by agent and by model, from the usage_records table. */
export function UsagePage() {
  const [days, setDays] = useState<number>(30)
  const { data, isPending, isError, error } = useUsageSummary(days)

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Usage</h1>
          <p className="mt-1 text-sm text-slate-500">
            LLM spend across all runs, priced per call from the model price table.
          </p>
        </div>
        <div role="group" aria-label="Time range" className="flex rounded-lg border border-slate-200 bg-white p-0.5">
          {RANGES.map((r) => (
            <button
              key={r}
              type="button"
              aria-pressed={days === r}
              onClick={() => setDays(r)}
              className={`rounded-md px-3 py-1 text-xs ${
                days === r ? 'bg-slate-900 font-medium text-white' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              {r} days
            </button>
          ))}
        </div>
      </div>

      {isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {isError && <p className="text-sm text-rose-600">{error.message}</p>}
      {data && <UsageBody data={data} days={days} />}
    </div>
  )
}

function UsageBody({ data, days }: { data: NonNullable<ReturnType<typeof useUsageSummary>['data']>; days: number }) {
  const daily = fillDays(data.by_day, days)
  const tokens = data.prompt_tokens + data.completion_tokens
  if (data.calls === 0) {
    return (
      <p className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
        No LLM usage in the last {days} days. <Link to="/" className="text-indigo-600 hover:underline">Run a task</Link> to see spend here.
      </p>
    )
  }
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Kpi label="Total spend" value={formatUsd(data.total_cost_usd)} sub={`last ${days} days`} />
        <Kpi label="Runs" value={String(data.runs)} sub={`${formatUsd(data.total_cost_usd / Math.max(1, data.runs))} per run`} />
        <Kpi label="LLM calls" value={data.calls.toLocaleString('en-US')} sub={`${formatUsd(data.total_cost_usd / data.calls)} per call`} />
        <Kpi
          label="Tokens"
          value={formatTokens(tokens)}
          sub={`${formatTokens(data.prompt_tokens)} in · ${formatTokens(data.completion_tokens)} out`}
        />
      </div>
      {data.unpriced_calls > 0 && (
        <p role="status" className="rounded-md bg-orange-50 p-3 text-xs text-orange-900">
          ⚠ {data.unpriced_calls} call(s) used a model with no price and were counted as $0. Add it to
          MODEL_PRICE_OVERRIDES.
        </p>
      )}

      <Card title="Cost per day">
        <div className="h-56">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={daily} margin={{ top: 8, right: 8, bottom: 0, left: 0 }} barCategoryGap={2}>
              <CartesianGrid vertical={false} stroke={GRID} />
              <XAxis
                dataKey="key"
                tickFormatter={shortDate}
                tick={AXIS}
                tickLine={false}
                axisLine={{ stroke: '#d4d4d4' }}
                minTickGap={24}
              />
              <YAxis tickFormatter={(v: number) => formatUsd(v)} tick={AXIS} tickLine={false} axisLine={false} width={64} />
              <Tooltip
                cursor={{ fill: '#f1f5f9' }}
                content={(p) => (
                  <BucketTip
                    active={p.active}
                    payload={p.payload as unknown as TipProps['payload']}
                    title={(b) => shortDate(b.key)}
                  />
                )}
              />
              <Bar dataKey="cost_usd" name="Cost" fill={SERIES} radius={[4, 4, 0, 0]} maxBarSize={28} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <details className="mt-2">
          <summary className="cursor-pointer text-xs text-slate-500">Show as table</summary>
          <div className="mt-2">
            <BucketTable rows={daily.filter((d) => d.calls > 0)} label="Day" name={shortDate} />
          </div>
        </details>
      </Card>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Cost by agent">
          <div style={{ height: data.by_agent.length * 40 + 16 }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.by_agent} layout="vertical" margin={{ top: 0, right: 16, bottom: 0, left: 0 }} barCategoryGap={8}>
                <XAxis type="number" hide />
                <YAxis
                  type="category"
                  dataKey="key"
                  tickFormatter={agentLabel}
                  tick={{ ...AXIS, fill: '#191919' }}
                  tickLine={false}
                  axisLine={false}
                  width={88}
                />
                <Tooltip
                  cursor={{ fill: '#f1f5f9' }}
                  content={(p) => (
                    <BucketTip
                      active={p.active}
                      payload={p.payload as unknown as TipProps['payload']}
                      title={(b) => agentLabel(b.key)}
                    />
                  )}
                />
                <Bar dataKey="cost_usd" radius={[0, 4, 4, 0]} maxBarSize={22}>
                  {data.by_agent.map((b) => (
                    <Cell key={b.key} fill={agentHex(b.key)} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="mt-3">
            <BucketTable rows={data.by_agent} label="Agent" name={agentLabel} />
          </div>
        </Card>

        <Card title="Cost by model">
          <div style={{ height: data.by_model.length * 40 + 16 }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.by_model} layout="vertical" margin={{ top: 0, right: 16, bottom: 0, left: 0 }} barCategoryGap={8}>
                <XAxis type="number" hide />
                <YAxis
                  type="category"
                  dataKey="key"
                  tick={{ ...AXIS, fill: '#191919' }}
                  tickLine={false}
                  axisLine={false}
                  width={140}
                />
                <Tooltip
                  cursor={{ fill: '#f1f5f9' }}
                  content={(p) => (
                    <BucketTip
                      active={p.active}
                      payload={p.payload as unknown as TipProps['payload']}
                      title={(b) => b.key}
                    />
                  )}
                />
                <Bar dataKey="cost_usd" fill={SERIES} radius={[0, 4, 4, 0]} maxBarSize={22} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="mt-3">
            <BucketTable rows={data.by_model} label="Model" name={(k) => k} />
          </div>
        </Card>
      </div>

      <Card title="Most expensive runs">
        <table className="w-full text-xs tabular-nums">
          <thead>
            <tr className="border-b border-slate-200 text-left text-slate-500">
              <th className="py-1.5 font-medium">Task</th>
              <th className="py-1.5 font-medium">Status</th>
              <th className="py-1.5 text-right font-medium">Cost</th>
              <th className="py-1.5 text-right font-medium">Budget</th>
              <th className="py-1.5 text-right font-medium" />
            </tr>
          </thead>
          <tbody>
            {data.top_runs.map((r) => (
              <tr key={r.run_id} className="border-b border-slate-50">
                <td className="max-w-80 py-1.5">
                  <Link to={`/tasks/${r.task_id}?run=${r.run_id}`} className="font-medium text-slate-800 hover:text-indigo-700">
                    {r.company ?? 'Untitled'}
                  </Link>
                  <p className="truncate text-slate-500">{r.prompt}</p>
                </td>
                <td className="py-1.5">
                  <StatusBadge status={r.status} />
                </td>
                <td className="py-1.5 text-right font-medium text-slate-900">{formatUsd(r.cost_usd)}</td>
                <td className="py-1.5 text-right text-slate-500">{formatUsd(r.budget_usd)}</td>
                <td className="py-1.5 text-right">
                  <Link to={`/runs/${r.run_id}/trace`} className="text-indigo-600 hover:underline">
                    Trace
                  </Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </>
  )
}
