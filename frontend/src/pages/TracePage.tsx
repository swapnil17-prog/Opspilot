import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { formatMs, formatTokens, formatUsd, useTrace } from '../api/observability'
import type { Span, Trace } from '../api/types'
import { BudgetMeter } from '../components/BudgetMeter'
import { StatusBadge } from '../components/StatusBadge'
import { TraceWaterfall, WaterfallLegend } from '../components/TraceWaterfall'
import { agentHex, agentLabel } from '../components/labels'

const AGENT_ORDER = [
  'supervisor',
  'memory',
  'researcher',
  'inbox_analyst',
  'doc_analyst',
  'writer',
  'critic',
  'emailer',
]

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div>
      <p className="text-xs text-slate-500">{label}</p>
      <p className="text-lg font-semibold text-slate-900 tabular-nums">{value}</p>
      {sub && <p className="text-xs text-slate-500 tabular-nums">{sub}</p>}
    </div>
  )
}

function Payload({ label, value }: { label: string; value: unknown }) {
  if (value == null || value === '') return null
  let text = typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  try {
    // Payloads are stored as JSON strings; pretty-print them when they parse.
    if (typeof value === 'string' && /^[[{]/.test(value)) text = JSON.stringify(JSON.parse(value), null, 2)
  } catch {
    // truncated or not JSON: show as is
  }
  return (
    <div>
      <p className="mb-1 text-xs font-medium text-slate-500">{label}</p>
      <pre className="max-h-72 overflow-auto rounded-md bg-slate-50 p-2.5 text-[11px] leading-relaxed whitespace-pre-wrap break-words text-slate-700">
        {text}
      </pre>
    </div>
  )
}

function SpanDetail({ span }: { span: Span }) {
  return (
    <div className="space-y-3">
      <div>
        <p className="font-medium text-slate-900">{span.name}</p>
        <p className="flex items-center gap-1.5 text-xs text-slate-500">
          <span className="size-2 rounded-full" style={{ background: agentHex(span.agent) }} />
          {agentLabel(span.agent)} · {span.kind} · {span.status}
        </p>
      </div>
      <dl className="grid grid-cols-2 gap-y-1 text-xs tabular-nums">
        <dt className="text-slate-500">Start</dt>
        <dd className="text-right">{formatMs(span.start_offset_ms)}</dd>
        <dt className="text-slate-500">Latency</dt>
        <dd className="text-right">{formatMs(span.latency_ms)}</dd>
        {span.kind === 'llm' && (
          <>
            <dt className="text-slate-500">Model</dt>
            <dd className="truncate text-right">{span.model ?? '—'}</dd>
            <dt className="text-slate-500">Prompt tokens</dt>
            <dd className="text-right">{formatTokens(span.prompt_tokens)}</dd>
            <dt className="text-slate-500">Completion tokens</dt>
            <dd className="text-right">{formatTokens(span.completion_tokens)}</dd>
            <dt className="text-slate-500">Cost</dt>
            <dd className="text-right font-medium text-slate-900">
              {formatUsd(span.cost_usd)}
              {span.priced === false && <span className="ml-1 text-orange-800">(no price)</span>}
            </dd>
          </>
        )}
      </dl>
      {span.error && (
        <p role="alert" className="rounded-md bg-rose-50 p-2 text-xs break-words text-rose-800">
          {span.error}
        </p>
      )}
      <Payload label="Input" value={span.input} />
      <Payload label="Output" value={span.output} />
      <p className="text-[10px] break-all text-slate-400">span {span.span_id}</p>
    </div>
  )
}

/** Trace viewer: nested waterfall of every graph step, LLM call and tool call in one run. */
export function TracePage() {
  const { runId = '' } = useParams()
  const { data: trace, isPending, isError, error } = useTrace(runId)
  const [selected, setSelected] = useState<string | null>(null)

  if (isPending) return <p className="text-sm text-slate-500">Loading trace…</p>
  if (isError) return <p className="text-sm text-rose-600">{error.message}</p>

  const spans = trace.spans
  const llm = spans.filter((s) => s.kind === 'llm')
  const tools = spans.filter((s) => s.kind === 'tool')
  const root = spans.find((s) => s.parent_id === null)
  const agents = AGENT_ORDER.filter((a) => spans.some((s) => s.agent === a))
  const current = spans.find((s) => s.span_id === selected) ?? null
  const mismatch = Math.abs(trace.span_cost_usd - trace.cost_usd) > 1e-7

  return (
    <div className="space-y-6">
      <div>
        <Link to={`/tasks/${trace.task_id}?run=${runId}`} className="text-xs text-indigo-600 hover:underline">
          ← Back to run
        </Link>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Trace</h1>
          <StatusBadge status={trace.status} />
        </div>
        {trace.error && <p className="mt-1 text-sm text-slate-600">{trace.error}</p>}
      </div>

      <div className="grid gap-4 rounded-lg border border-slate-200 bg-white p-4 sm:grid-cols-2 lg:grid-cols-[1.6fr_1fr_1fr_1fr_1fr]">
        <div>
          <p className="mb-1 text-xs text-slate-500">Run total</p>
          <BudgetMeter
            cost={trace.cost_usd}
            budget={trace.budget_usd}
            exceeded={trace.status === 'budget_exceeded'}
          />
          <p className={`mt-1 text-[11px] ${mismatch ? 'text-orange-800' : 'text-slate-400'}`}>
            {mismatch
              ? `Spans add up to ${formatUsd(trace.span_cost_usd)} (still syncing)`
              : 'Equals the sum of all LLM span costs'}
          </p>
        </div>
        <Stat
          label="Tokens"
          value={formatTokens(trace.prompt_tokens + trace.completion_tokens)}
          sub={`${formatTokens(trace.prompt_tokens)} in · ${formatTokens(trace.completion_tokens)} out`}
        />
        <Stat label="LLM calls" value={String(llm.length)} />
        <Stat label="Tool calls" value={String(tools.length)} />
        <Stat label="Duration" value={formatMs(root?.latency_ms)} sub={`${spans.length} spans`} />
      </div>

      <ModelsUsed trace={trace} llm={llm} />

      {spans.length === 0 ? (
        <p className="text-sm text-slate-500">No spans recorded for this run.</p>
      ) : (
        <div className="grid gap-6 xl:grid-cols-[1fr_22rem]">
          <section className="min-w-0 space-y-3 rounded-lg border border-slate-200 bg-white p-4">
            <WaterfallLegend agents={agents} />
            <div className="overflow-x-auto">
              <div className="min-w-[46rem]">
                <TraceWaterfall
                  spans={spans}
                  selected={selected}
                  onSelect={setSelected}
                  routed={trace.models}
                />
              </div>
            </div>
          </section>
          <aside className="h-fit rounded-lg border border-slate-200 bg-white p-4 xl:sticky xl:top-4">
            {current ? (
              <SpanDetail span={current} />
            ) : (
              <p className="text-sm text-slate-500">Select a span to see its input and output.</p>
            )}
          </aside>
        </div>
      )}
    </div>
  )
}

/** Router decisions for this run: which model each agent used, with cost, and any fallbacks. */
function ModelsUsed({ trace, llm }: { trace: Trace; llm: Span[] }) {
  const rows = Object.entries(trace.models ?? {})
    .map(([agent, m]) => {
      // The planner's calls are recorded under the supervisor agent.
      const spanAgent = agent === 'planner' ? 'supervisor' : agent
      const calls = llm.filter((s) => s.agent === spanAgent)
      return { agent, m, calls: calls.length, cost: calls.reduce((n, s) => n + s.cost_usd, 0) }
    })
    .filter((r) => r.calls > 0)
  if (rows.length === 0) return null
  return (
    <section className="rounded-lg border border-slate-200 bg-white p-4" aria-labelledby="models-h">
      <h2 id="models-h" className="text-sm font-semibold text-slate-900">
        Models used
      </h2>
      <p className="text-xs text-slate-500">
        Chosen per agent by the router from <code>config/llm.toml</code>.
      </p>
      <table className="mt-2 w-full text-xs">
        <thead className="text-left text-slate-500">
          <tr>
            <th className="py-1 font-medium">Agent</th>
            <th className="py-1 pr-3 font-medium">Role</th>
            <th className="py-1 font-medium">Model</th>
            <th className="py-1 pl-4 text-right font-medium">Calls</th>
            <th className="py-1 pl-4 text-right font-medium">Cost</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-50">
          {rows.map(({ agent, m, calls, cost }) => (
            <tr key={agent}>
              <td className="py-1.5">
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className="size-2 rounded-full"
                    style={{ background: agentHex(agent === 'planner' ? 'supervisor' : agent) }}
                    aria-hidden
                  />
                  {agent === 'planner' ? 'Planner' : agentLabel(agent)}
                </span>
              </td>
              <td className="py-1.5 pr-3 text-slate-500">{m.role.replace('_', ' ')}</td>
              <td className="py-1.5">
                <span className="font-mono text-[11px] text-slate-800">
                  {m.provider}:{m.model}
                </span>
                {m.overridden && (
                  <span className="ml-1.5 rounded bg-indigo-50 px-1 text-[10px] text-indigo-700">this run</span>
                )}
                {m.fallback && (
                  <span className="ml-1.5 rounded bg-orange-50 px-1 text-[10px] text-orange-800" title={m.skipped.join('; ')}>
                    fallback
                  </span>
                )}
                {m.fallback && <p className="text-[11px] text-slate-500">Skipped {m.skipped.join('; ')}</p>}
              </td>
              <td className="py-1.5 pl-4 text-right tabular-nums">{calls}</td>
              <td className="py-1.5 pl-4 text-right tabular-nums">{formatUsd(cost)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}
