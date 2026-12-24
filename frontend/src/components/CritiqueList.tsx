import type { Critique } from '../api/types'

const DECISION: Record<Critique['decision'], { label: string; cls: string }> = {
  accept: { label: 'Accepted', cls: 'bg-emerald-400/10 text-emerald-300' },
  revise: { label: 'Revision requested', cls: 'bg-amber-400/10 text-amber-300' },
  accept_max_revisions: { label: 'Revision limit reached', cls: 'bg-raised text-ink-2' },
}

export function CritiqueList({ critiques }: { critiques: Critique[] }) {
  if (critiques.length === 0) return <p className="text-sm text-muted">No reviews yet.</p>
  return (
    <div className="space-y-4">
      {critiques.map((c) => (
        <section key={c.version} className="rounded-lg border border-line p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-ink">Draft v{c.version}</h3>
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold tabular-nums text-ink">{c.overall.toFixed(1)}/5</span>
              <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${DECISION[c.decision].cls}`}>
                {DECISION[c.decision].label}
              </span>
            </div>
          </div>
          <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 sm:grid-cols-5">
            {Object.entries(c.scores).map(([name, score]) => (
              <div key={name}>
                <dt className="text-[11px] text-muted capitalize">{name}</dt>
                <dd className="flex items-center gap-1.5">
                  <span className="h-1.5 flex-1 rounded-full bg-raised">
                    <span
                      className="block h-1.5 rounded-full bg-accent"
                      style={{ width: `${(score / 5) * 100}%` }}
                    />
                  </span>
                  <span className="text-xs tabular-nums text-ink-2">{score}</span>
                </dd>
              </div>
            ))}
          </dl>
          {c.revisions.length > 0 && (
            <ul className="mt-3 list-disc space-y-0.5 pl-5 text-sm text-ink-2">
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
