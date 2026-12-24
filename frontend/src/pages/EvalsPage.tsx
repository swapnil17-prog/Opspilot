import { Fragment, useState } from 'react'
import { Link } from 'react-router'
import { Bar, BarChart, CartesianGrid, LabelList, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useEvalRun, useEvalRuns, useEvalSuite, useStartEvalRun } from '../api/evals'
import { formatMs, formatUsd } from '../api/observability'
import type { EvalResult, EvalRunDetail, EvalRunSummary, ModelOverrides } from '../api/types'
import { ModelPicker } from '../components/ModelPicker'

// Categorical slots 1 and 2 of the validated palette (see components/labels.ts).
const BLUE = '#257de0'
const ORANGE = '#f47230'
const AXIS = { fontSize: 11, fill: '#666666' }
const GRID = '#ececec'
const TREND_RUNS = 12

const percent = (v: number | null) => (v == null ? '—' : `${Math.round(v * 100)}%`)
const when = (iso: string) =>
  new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })

/** Eval suite results: headline numbers, trend across runs, per-task detail, and A/B comparison. */
export function EvalsPage() {
  const runs = useEvalRuns()
  const [picked, setPicked] = useState<string | null>(null)
  const [baseline, setBaseline] = useState<string | null>(null)
  const [form, setForm] = useState(false)

  const list = runs.data ?? []
  const id = picked ?? list[0]?.id ?? null
  const run = useEvalRun(id)
  const base = useEvalRun(baseline === id ? null : baseline)
  const complete = list.filter((r) => r.status === 'completed')

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Evals</h1>
          <p className="mt-1 text-sm text-slate-500">
            Fixed tasks with controlled inputs, checked in code and graded by an LLM judge.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setForm(!form)}
          aria-expanded={form}
          className="rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700"
        >
          Run evals
        </button>
      </div>

      {form && (
        <StartForm
          onStarted={(r) => {
            setForm(false)
            setPicked(r.id)
          }}
        />
      )}
      {runs.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {runs.isError && <p className="text-sm text-rose-600">{runs.error.message}</p>}
      {runs.data && list.length === 0 && (
        <p className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
          No eval runs yet. Start one here, or run <code>python -m app.evals</code> in the api container.
        </p>
      )}

      {complete.length > 0 && <Trends runs={complete.slice(0, TREND_RUNS).reverse()} selected={id} />}

      {list.length > 0 && (
        <div className="flex flex-wrap items-end gap-4">
          <RunSelect label="Eval run" value={id ?? ''} runs={list} onChange={(v) => setPicked(v)} />
          <RunSelect
            label="Compare with"
            value={baseline === id ? '' : (baseline ?? '')}
            runs={list.filter((r) => r.id !== id && r.status === 'completed')}
            onChange={(v) => setBaseline(v || null)}
            none="Nothing"
          />
        </div>
      )}
      {run.isError && <p className="text-sm text-rose-600">{run.error.message}</p>}
      {run.data && <RunDetail run={run.data} base={baseline && baseline !== id ? (base.data ?? null) : null} />}
    </div>
  )
}

function RunSelect({
  label,
  value,
  runs,
  onChange,
  none,
}: {
  label: string
  value: string
  runs: EvalRunSummary[]
  onChange: (id: string) => void
  none?: string
}) {
  return (
    <label className="text-xs text-slate-500">
      {label}
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="mt-1 block w-80 max-w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-800 outline-none focus:border-indigo-500"
      >
        {none && <option value="">{none}</option>}
        {runs.map((r) => (
          <option key={r.id} value={r.id}>
            {r.label} ({r.status === 'completed' ? percent(r.success_rate) : r.status}, {when(r.created_at)})
          </option>
        ))}
      </select>
    </label>
  )
}

function StartForm({ onStarted }: { onStarted: (r: EvalRunDetail) => void }) {
  const suite = useEvalSuite()
  const start = useStartEvalRun()
  const [label, setLabel] = useState('')
  const [chosen, setChosen] = useState<string[]>([])
  const [overrides, setOverrides] = useState<ModelOverrides>({})
  if (suite.isError) return <p className="text-sm text-rose-600">{suite.error.message}</p>
  if (!suite.data) return null
  const categories = [...new Set(suite.data.fixtures.map((f) => f.category))]
  const count = suite.data.fixtures.filter((f) => !chosen.length || chosen.includes(f.category)).length

  return (
    <form
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
      onSubmit={(e) => {
        e.preventDefault()
        start.mutate(
          { label: label.trim() || undefined, categories: chosen, model_overrides: overrides },
          { onSuccess: onStarted },
        )
      }}
    >
      <label className="block text-xs text-slate-500">
        Name (optional)
        <input
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          maxLength={200}
          placeholder="e.g. Gemini as writer"
          className="mt-1 block w-full max-w-md rounded-md border border-slate-300 px-2 py-1.5 text-sm text-slate-800 outline-none focus:border-indigo-500"
        />
      </label>
      <fieldset className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-700">
        <legend className="mb-1 text-slate-500">Categories (none ticked = all)</legend>
        {categories.map((c) => (
          <label key={c} className="flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={chosen.includes(c)}
              onChange={() => setChosen(chosen.includes(c) ? chosen.filter((x) => x !== c) : [...chosen, c])}
            />
            {c}
          </label>
        ))}
      </fieldset>
      <ModelPicker value={overrides} onChange={setOverrides} />
      <p className="text-xs text-slate-500">
        Runs {count} tasks through the real agents, so real models cost real money: at most{' '}
        {formatUsd(suite.data.max_cost_usd)} for the whole suite, plus the judge ({suite.data.judge ?? 'no model available'}).
        The web and the mailbox are simulated; no email is sent.
      </p>
      {start.isError && <p className="text-xs text-rose-600">{start.error.message}</p>}
      <button
        type="submit"
        disabled={start.isPending}
        className="rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
      >
        {start.isPending ? 'Starting…' : `Run ${count} tasks`}
      </button>
    </form>
  )
}

// --- trend across runs ----------------------------------------------------------------------

interface TrendRow {
  id: string
  n: string
  label: string
  success: number
  cost: number
  p50: number
  p95: number
}

function TrendTip({ active, row }: { active?: boolean; row?: TrendRow }) {
  if (!active || !row) return null
  return (
    <div className="max-w-64 rounded-md border border-slate-200 bg-white p-2.5 text-xs shadow-lg">
      <p className="mb-1 font-medium text-slate-900">{row.label}</p>
      <dl className="grid grid-cols-[auto_auto] gap-x-4 gap-y-0.5 tabular-nums">
        <dt className="text-slate-500">Success rate</dt>
        <dd className="text-right">{percent(row.success)}</dd>
        <dt className="text-slate-500">Average cost</dt>
        <dd className="text-right">{formatUsd(row.cost)}</dd>
        <dt className="text-slate-500">p50 / p95</dt>
        <dd className="text-right">
          {formatMs(row.p50)} / {formatMs(row.p95)}
        </dd>
      </dl>
    </div>
  )
}

/** Three small charts with one axis each, oldest run first. */
function Trends({ runs, selected }: { runs: EvalRunSummary[]; selected: string | null }) {
  const rows: TrendRow[] = runs.map((r, i) => ({
    id: r.id,
    n: `#${i + 1}`,
    label: `#${i + 1} ${r.label}`,
    success: r.success_rate ?? 0,
    cost: r.avg_cost_usd ?? 0,
    p50: r.p50_latency_ms ?? 0,
    p95: r.p95_latency_ms ?? 0,
  }))
  const mixed = new Set(runs.map((r) => `${r.config.suite_version}/${r.total}`)).size > 1
  const tip = (
    <Tooltip
      cursor={{ fill: '#f1f5f9' }}
      content={(p) => <TrendTip active={p.active} row={(p.payload as unknown as { payload: TrendRow }[] | undefined)?.[0]?.payload} />}
    />
  )
  const x = (
    <XAxis dataKey="n" tick={AXIS} tickLine={false} axisLine={{ stroke: '#d4d4d4' }} />
  )
  const chart = (title: string, body: React.ReactElement) => (
    <section className="rounded-lg border border-slate-200 bg-white p-4">
      <h2 className="mb-3 text-sm font-semibold text-slate-900">{title}</h2>
      <div className="h-44">
        <ResponsiveContainer width="100%" height="100%">
          {body}
        </ResponsiveContainer>
      </div>
    </section>
  )
  const margin = { top: 16, right: 4, bottom: 0, left: 0 }
  return (
    <div>
      <div className="grid gap-4 lg:grid-cols-3">
        {chart(
          'Success rate',
          <BarChart data={rows} margin={margin}>
            <CartesianGrid vertical={false} stroke={GRID} />
            {x}
            <YAxis domain={[0, 1]} ticks={[0, 0.5, 1]} tickFormatter={percent} tick={AXIS} tickLine={false} axisLine={false} width={40} />
            {tip}
            <Bar dataKey="success" name="Success rate" fill={BLUE} radius={[4, 4, 0, 0]} maxBarSize={28}>
              <LabelList dataKey="success" position="top" formatter={(v) => percent(Number(v))} style={{ fontSize: 11, fill: '#404040' }} />
            </Bar>
          </BarChart>,
        )}
        {chart(
          'Average cost per task',
          <BarChart data={rows} margin={margin}>
            <CartesianGrid vertical={false} stroke={GRID} />
            {x}
            <YAxis tickFormatter={(v: number) => formatUsd(v)} tick={AXIS} tickLine={false} axisLine={false} width={64} tickCount={4} />
            {tip}
            <Bar dataKey="cost" name="Average cost" fill={BLUE} radius={[4, 4, 0, 0]} maxBarSize={28} />
          </BarChart>,
        )}
        {chart(
          'Latency per task',
          <BarChart data={rows} margin={margin} barGap={2}>
            <CartesianGrid vertical={false} stroke={GRID} />
            {x}
            <YAxis tickFormatter={(v: number) => `${v / 1000}s`} tick={AXIS} tickLine={false} axisLine={false} width={40} tickCount={4} />
            {tip}
            <Legend verticalAlign="top" align="right" height={24} iconSize={8} formatter={(v) => <span className="text-xs text-slate-600">{v}</span>} />
            <Bar dataKey="p50" name="p50" fill={BLUE} radius={[4, 4, 0, 0]} maxBarSize={18} />
            <Bar dataKey="p95" name="p95" fill={ORANGE} radius={[4, 4, 0, 0]} maxBarSize={18} />
          </BarChart>,
        )}
      </div>
      {mixed && (
        <p className="mt-2 text-xs text-slate-500">
          ⚠ Some of these runs used different tasks or an older suite version, so they are not strictly comparable.
        </p>
      )}
      <details className="mt-2">
        <summary className="cursor-pointer text-xs text-slate-500">All runs as a table</summary>
        <div className="mt-2 overflow-x-auto rounded-lg border border-slate-200 bg-white p-3">
          <table className="w-full min-w-[40rem] text-xs tabular-nums">
            <thead className="text-left text-slate-500">
              <tr className="border-b border-slate-200">
                <th className="py-1.5 font-medium">Run</th>
                <th className="py-1.5 font-medium">Writer model</th>
                <th className="py-1.5 text-right font-medium">Success</th>
                <th className="py-1.5 text-right font-medium">Judge</th>
                <th className="py-1.5 text-right font-medium">Avg cost</th>
                <th className="py-1.5 text-right font-medium">p50</th>
                <th className="py-1.5 text-right font-medium">p95</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r, i) => (
                <tr key={r.id} className={`border-b border-slate-50 ${r.id === selected ? 'bg-indigo-50/50' : ''}`}>
                  <td className="py-1.5 text-slate-800">#{i + 1} {r.label}</td>
                  <td className="py-1.5 font-mono text-[11px] text-slate-600">{r.config.models.writer}</td>
                  <td className="py-1.5 text-right">{percent(r.success_rate)} ({r.passed}/{r.total})</td>
                  <td className="py-1.5 text-right">{r.avg_score?.toFixed(2) ?? '—'}</td>
                  <td className="py-1.5 text-right">{formatUsd(r.avg_cost_usd ?? 0)}</td>
                  <td className="py-1.5 text-right">{formatMs(r.p50_latency_ms)}</td>
                  <td className="py-1.5 text-right">{formatMs(r.p95_latency_ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  )
}

// --- one run --------------------------------------------------------------------------------

function Kpi({ label, value, before }: { label: string; value: string; before?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <p className="text-xs text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold tracking-tight text-slate-900 tabular-nums">{value}</p>
      {before && <p className="mt-0.5 text-xs text-slate-500 tabular-nums">compared run: {before}</p>}
    </div>
  )
}

function Outcome({ r }: { r?: EvalResult }) {
  if (!r) return <span className="text-slate-400">not run</span>
  if (r.status === 'pending') return <span className="text-slate-400">waiting</span>
  if (r.status === 'running') return <span className="animate-pulse text-amber-700">running…</span>
  if (r.status === 'error') return <span className="text-orange-800">⚠ not graded</span>
  return r.passed ? (
    <span className="text-emerald-800">✓ passed</span>
  ) : (
    <span className="text-rose-700">✕ failed</span>
  )
}

function RunDetail({ run, base }: { run: EvalRunDetail; base: EvalRunDetail | null }) {
  const [open, setOpen] = useState<string | null>(null)
  const before = new Map(base?.results.map((r) => [r.fixture_id, r]))
  const changed = base
    ? run.results.filter((r) => {
        const b = before.get(r.fixture_id)
        return b && b.passed !== null && r.passed !== null && b.passed !== r.passed
      })
    : []

  return (
    <div className="space-y-4">
      {run.status === 'running' && (
        <p role="status" className="rounded-md bg-amber-50 p-3 text-sm text-amber-900">
          Running: {run.completed} of {run.total} tasks graded.
        </p>
      )}
      {run.status === 'failed' && (
        <p role="alert" className="rounded-md bg-rose-50 p-3 text-sm text-rose-800">
          The eval run stopped early: {run.error}
        </p>
      )}
      {run.status === 'completed' && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <Kpi
            label={`Success rate (${run.passed} of ${run.total})`}
            value={percent(run.success_rate)}
            before={base ? percent(base.success_rate) : undefined}
          />
          <Kpi
            label="Average judge score (1–5)"
            value={run.avg_score?.toFixed(2) ?? '—'}
            before={base ? (base.avg_score?.toFixed(2) ?? '—') : undefined}
          />
          <Kpi
            label="Average cost per task"
            value={formatUsd(run.avg_cost_usd ?? 0)}
            before={base ? formatUsd(base.avg_cost_usd ?? 0) : undefined}
          />
          <Kpi label="p50 latency" value={formatMs(run.p50_latency_ms)} before={base ? formatMs(base.p50_latency_ms) : undefined} />
          <Kpi label="p95 latency" value={formatMs(run.p95_latency_ms)} before={base ? formatMs(base.p95_latency_ms) : undefined} />
        </div>
      )}
      <p className="text-xs text-slate-500">
        Writer <code>{run.config.models.writer}</code>, judge <code>{run.config.judge}</code> (cost{' '}
        {formatUsd(run.judge_cost_usd ?? 0)}, not included above), suite {run.config.suite_version}, started from the{' '}
        {run.source === 'cli' ? 'command line' : 'web app'}.
        {base && ` ${changed.length} task(s) changed outcome.`}
      </p>
      {run.config.models.writer.startsWith('fake:') && (
        <p className="rounded-md bg-slate-100 p-3 text-xs text-slate-700">
          These results come from the built-in offline models and an offline judge. They show that the
          pipeline works, not how good the agents are. Add API keys for a meaningful score.
        </p>
      )}

      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white p-4">
        <table className="w-full min-w-[46rem] text-xs tabular-nums">
          <thead className="text-left text-slate-500">
            <tr className="border-b border-slate-200">
              <th className="py-1.5 font-medium">Task</th>
              <th className="py-1.5 font-medium">Outcome</th>
              {base && <th className="py-1.5 font-medium">Compared run</th>}
              <th className="py-1.5 text-right font-medium">Judge</th>
              <th className="py-1.5 text-right font-medium">Cost</th>
              <th className="py-1.5 text-right font-medium">Latency</th>
              <th className="py-1.5 font-medium" />
            </tr>
          </thead>
          <tbody>
            {run.results.map((r) => {
              const b = before.get(r.fixture_id)
              const expanded = open === r.fixture_id
              return (
                <Fragment key={r.fixture_id}>
                  <tr className={`border-b border-slate-50 ${changed.includes(r) ? 'bg-amber-50/60' : ''}`}>
                    <td className="py-2 pr-3">
                      <button
                        type="button"
                        aria-expanded={expanded}
                        onClick={() => setOpen(expanded ? null : r.fixture_id)}
                        className="text-left font-medium text-slate-800 hover:text-indigo-700"
                      >
                        <span aria-hidden className="mr-1 inline-block w-3 text-slate-400">{expanded ? '▾' : '▸'}</span>
                        {r.title}
                      </button>
                      <p className="pl-4 text-slate-500">{r.category} · {r.fixture_id}</p>
                    </td>
                    <td className="py-2 pr-3 whitespace-nowrap"><Outcome r={r} /></td>
                    {base && (
                      <td className="py-2 pr-3 whitespace-nowrap">
                        <Outcome r={b} />
                        {b?.score != null && <span className="ml-1.5 text-slate-500">{b.score.toFixed(2)}</span>}
                      </td>
                    )}
                    <td className="py-2 text-right">{r.score?.toFixed(2) ?? '—'}</td>
                    <td className="py-2 text-right">{r.cost_usd == null ? '—' : formatUsd(r.cost_usd)}</td>
                    <td className="py-2 text-right">{formatMs(r.latency_ms)}</td>
                    <td className="py-2 pl-3 text-right whitespace-nowrap">
                      {r.run_id && r.task_id && (
                        <>
                          <Link to={`/tasks/${r.task_id}?run=${r.run_id}`} className="text-indigo-600 hover:underline">Run</Link>
                          {' · '}
                          <Link to={`/runs/${r.run_id}/trace`} className="text-indigo-600 hover:underline">Trace</Link>
                        </>
                      )}
                    </td>
                  </tr>
                  {expanded && (
                    <tr className="border-b border-slate-100 bg-slate-50">
                      <td colSpan={base ? 7 : 6} className="p-4">
                        <ResultDetail r={r} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function ResultDetail({ r }: { r: EvalResult }) {
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <div>
        <h3 className="mb-1.5 font-semibold text-slate-900">Checks</h3>
        {r.checks.length === 0 && <p className="text-slate-500">Nothing checked yet.</p>}
        <ul className="space-y-1">
          {r.checks.map((c) => (
            <li key={c.name}>
              <span className={c.passed ? 'text-emerald-800' : 'text-rose-700'}>
                {c.passed ? '✓' : '✕'} <span className="sr-only">{c.passed ? 'passed' : 'failed'}: </span>
              </span>
              <span className="text-slate-800">{c.name}</span>
              <span className="text-slate-500"> ({c.detail})</span>
            </li>
          ))}
        </ul>
        {r.error && <p className="mt-2 text-orange-800">{r.error}</p>}
      </div>
      <div>
        <h3 className="mb-1.5 font-semibold text-slate-900">Judge</h3>
        {r.judge ? (
          <>
            <p className="mb-2 text-slate-600">{r.judge.summary}</p>
            <dl className="space-y-1.5">
              {Object.entries(r.judge.scores).map(([k, v]) => (
                <div key={k}>
                  <dt className="inline font-medium text-slate-800">{k.replace('_', ' ')}: {v}/5</dt>
                  <dd className="text-slate-500">{r.judge?.reasons[k]}</dd>
                </div>
              ))}
            </dl>
          </>
        ) : (
          <p className="text-slate-500">
            {r.status === 'done' ? 'Not judged: the run was meant to stop early, or did not finish.' : 'No verdict.'}
          </p>
        )}
      </div>
    </div>
  )
}
