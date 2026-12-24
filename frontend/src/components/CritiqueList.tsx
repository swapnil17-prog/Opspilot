import type { Critique } from '../api/types'

const DECISION: Record<Critique['decision'], { label: string; cls: string }> = {
  accept: { label: 'Accepted', cls: 'bg-emerald-50 text-emerald-800' },
  revise: { label: 'Revision requested', cls: 'bg-amber-50 text-amber-800' },
  accept_max_revisions: { label: 'Revision limit reached', cls: 'bg-slate-100 text-slate-700' },
}

export function CritiqueList({ critiques }: { critiques: Critique[] }) {
  if (critiques.length === 0) return <p className="text-sm text-slate-500">No reviews yet.</p>
  return (
    <div className="space-y-4">
      {critiques.map((c) => (
        <section key={c.version} className="rounded-lg border border-slate-200 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-slate-900">Draft v{c.version}</h3>
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold tabular-nums text-slate-900">{c.overall.toFixed(1)}/5</span>
              <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${DECISION[c.decision].cls}`}>
                {DECISION[c.decision].label}
              </span>
            </div>
          </div>
          <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 sm:grid-cols-5">
            {Object.entries(c.scores).map(([name, score]) => (
              <div key={name}>
                <dt className="text-[11px] text-slate-500 capitalize">{name}</dt>
                <dd className="flex items-center gap-1.5">
                  <span className="h-1.5 flex-1 rounded-full bg-slate-100">
                    <span
                      className="block h-1.5 rounded-full bg-indigo-500"
                      style={{ width: `${(score / 5) * 100}%` }}
                    />
                  </span>
                  <span className="text-xs tabular-nums text-slate-700">{score}</span>
                </dd>
              </div>
            ))}
          </dl>
          {c.revisions.length > 0 && (
            <ul className="mt-3 list-disc space-y-0.5 pl-5 text-sm text-slate-700">
              {c.revisions.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          )}
        </section>
      ))}
    </div>
  )
}
