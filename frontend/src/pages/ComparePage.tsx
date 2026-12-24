import { Link, useParams } from 'react-router'
import { formatMs, formatTokens, formatUsd } from '../api/observability'
import { useComparison } from '../api/replay'
import { isActive, type Comparison, type RunSide } from '../api/types'
import { MarkdownView } from '../components/MarkdownView'
import { StatusBadge } from '../components/StatusBadge'
import { agentHex, agentLabel } from '../components/labels'

const sideName = (s: RunSide) =>
  s.run.replay_from ? `Replay, ${s.run.replay_from.label.toLowerCase()}` : 'Original run'

const lastScore = (s: RunSide) => s.critiques.at(-1)?.overall ?? null

/** "+12%" / "−8%", or a dash when there is nothing to compare. */
function change(a: number | null, b: number | null): string {
  if (a == null || b == null || a === 0) return '—'
  const pct = Math.round(((b - a) / a) * 100)
  return pct === 0 ? 'same' : `${pct > 0 ? '+' : '−'}${Math.abs(pct)}%`
}

function modelOf(s: RunSide, agent: string): string {
  const used = s.by_agent.find((u) => u.agent === agent)?.models
  return used?.join(', ') ?? 'not run'
}

/** Two runs of the same task side by side: models, cost, time, critic score and output. */
export function ComparePage() {
  const { runId = '', otherId = '' } = useParams()
  const { data, isPending, isError, error } = useComparison(runId, otherId)
  if (isPending) return <p className="text-sm text-slate-500">Loading…</p>
  if (isError) return <p className="text-sm text-rose-600">{error.message}</p>
  return <Body data={data} />
}

function Body({ data }: { data: Comparison }) {
  // The older run goes on the left, whichever way the link was built.
  const [a, b] = data.a.run.created_at <= data.b.run.created_at ? [data.a, data.b] : [data.b, data.a]
  const unfinished = [a, b].some((s) => isActive(s.run.status) || s.run.status === 'awaiting_approval')
  const agents = [...new Set([...a.by_agent, ...b.by_agent].map((u) => u.agent))]
  const rows: { label: string; a: string; b: string; change: string }[] = [
    { label: 'LLM cost', a: formatUsd(a.cost_usd), b: formatUsd(b.cost_usd), change: change(a.cost_usd, b.cost_usd) },
    { label: 'Time in LLM calls', a: formatMs(a.llm_ms), b: formatMs(b.llm_ms), change: change(a.llm_ms, b.llm_ms) },
    { label: 'Tokens', a: formatTokens(a.tokens), b: formatTokens(b.tokens), change: change(a.tokens, b.tokens) },
    { label: 'LLM calls', a: String(a.calls), b: String(b.calls), change: change(a.calls, b.calls) },
    {
      label: 'Final critic score',
      a: lastScore(a)?.toFixed(2) ?? '—',
      b: lastScore(b)?.toFixed(2) ?? '—',
      change: change(lastScore(a), lastScore(b)),
    },
    { label: 'Draft versions', a: String(a.draft_version ?? '—'), b: String(b.draft_version ?? '—'), change: '' },
  ]

  return (
    <div className="space-y-6">
      <div>
        <Link to={`/tasks/${a.run.task_id}?run=${b.run.id}`} className="text-xs text-indigo-600 hover:underline">
          ← Back to run
        </Link>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight text-slate-900">
          Compare runs{data.company ? `: ${data.company}` : ''}
        </h1>
        <p className="mt-1 text-sm text-slate-500">{data.prompt}</p>
      </div>

      <section className="rounded-lg border border-slate-200 bg-white p-4">
        <p className="mb-3 text-xs text-slate-500">
          {data.since
            ? `Counted from where the replay started (${data.since.toLowerCase()}). Everything earlier was reused, so it is left out for both runs.`
            : data.comparable
              ? 'Both runs started from the same point, so the totals are like for like.'
              : '⚠ These runs started from different points, so their totals are not like for like.'}
        </p>
        {unfinished && (
          <p role="status" className="mb-3 rounded-md bg-amber-50 p-2.5 text-xs text-amber-900">
            One of these runs hasn’t finished, so its totals will still grow.
          </p>
        )}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[36rem] text-sm tabular-nums">
            <thead className="text-left text-xs text-slate-500">
              <tr className="border-b border-slate-200">
                <th className="py-2 font-medium" />
                {[a, b].map((s) => (
                  <th key={s.run.id} className="py-2 pl-4 font-medium">
                    <Link to={`/tasks/${s.run.task_id}?run=${s.run.id}`} className="text-slate-900 hover:underline">
                      {sideName(s)}
                    </Link>
                    <span className="ml-2">
                      <StatusBadge status={s.run.status} />
                    </span>
                  </th>
                ))}
                <th className="py-2 pl-4 text-right font-medium">Change</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.label} className="border-b border-slate-50">
                  <th scope="row" className="py-2 text-left text-xs font-normal text-slate-500">{r.label}</th>
                  <td className="py-2 pl-4 text-slate-900">{r.a}</td>
                  <td className="py-2 pl-4 text-slate-900">{r.b}</td>
                  <td className="py-2 pl-4 text-right text-slate-600">{r.change}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="rounded-lg border border-slate-200 bg-white p-4">
        <h2 className="mb-2 text-sm font-semibold text-slate-900">Model and cost by agent</h2>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[36rem] text-xs tabular-nums">
            <tbody>
              {agents.map((agent) => {
                const [ma, mb] = [modelOf(a, agent), modelOf(b, agent)]
                return (
                  <tr key={agent} className="border-b border-slate-50">
                    <th scope="row" className="py-2 text-left font-normal text-slate-800">
                      <span className="mr-1.5 inline-block size-2 rounded-full" style={{ background: agentHex(agent) }} aria-hidden />
                      {agentLabel(agent)}
                    </th>
                    {[a, b].map((s, i) => (
                      <td key={s.run.id} className="py-2 pl-4">
                        <span className={`font-mono text-[11px] ${i === 1 && ma !== mb ? 'rounded bg-indigo-50 px-1 text-indigo-700' : 'text-slate-600'}`}>
                          {i === 0 ? ma : mb}
                        </span>
                        <span className="ml-2 text-slate-900">
                          {formatUsd(s.by_agent.find((u) => u.agent === agent)?.cost_usd ?? 0)}
                        </span>
                      </td>
                    ))}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>

      <div className="grid gap-6 lg:grid-cols-2">
        {[a, b].map((s) => (
          <section key={s.run.id} className="min-w-0 rounded-lg border border-slate-200 bg-white p-5">
            <h2 className="mb-3 border-b border-slate-100 pb-2 text-sm font-semibold text-slate-900">{sideName(s)}</h2>
            {s.email && (
              <p className="mb-3 rounded-md bg-slate-50 p-2 text-xs text-slate-600">
                Email {s.email.status}: “{s.email.subject}” to {s.email.to.join(', ') || 'nobody'}
              </p>
            )}
            {s.result_markdown ? (
              <MarkdownView>{s.result_markdown}</MarkdownView>
            ) : (
              <p className="text-sm text-slate-500">No result yet.</p>
            )}
          </section>
        ))}
      </div>
    </div>
  )
}
