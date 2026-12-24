import { Link } from 'react-router'
import type { MemorySaved, RecalledMemory } from '../api/types'

/** What a run recalled from long-term memory at the start, and what it saved at the end. */
export function MemoryRunView({
  recalled,
  saved,
  company,
}: {
  recalled: RecalledMemory[]
  saved: MemorySaved | null
  company: string | null
}) {
  return (
    <div className="space-y-6 text-sm">
      <section>
        <h3 className="font-medium text-slate-900">Recalled at the start ({recalled.length})</h3>
        {recalled.length === 0 ? (
          <p className="mt-1 text-slate-500">
            Nothing was remembered about {company ?? 'this company'} yet.
          </p>
        ) : (
          <>
            <p className="mt-1 text-xs text-slate-500">
              The most relevant facts from earlier runs, given to the writer and critic.
            </p>
            <ul className="mt-2 space-y-1.5">
              {recalled.map((m) => (
                <li key={m.id} className="flex items-start gap-2">
                  <span className="mt-0.5 shrink-0 rounded bg-stone-100 px-1.5 py-0.5 text-[11px] text-stone-700">
                    {m.category}
                  </span>
                  <span className="text-slate-800">{m.fact}</span>
                  {m.score !== undefined && (
                    <span className="ml-auto shrink-0 text-xs text-slate-400 tabular-nums" title="Cosine similarity to this task">
                      {m.score.toFixed(2)}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
      <section>
        <h3 className="font-medium text-slate-900">Learned in this run</h3>
        {!saved ? (
          <p className="mt-1 text-slate-500">Facts are extracted when the run finishes.</p>
        ) : saved.error ? (
          <p className="mt-1 text-rose-700">Couldn't save memories: {saved.error}</p>
        ) : saved.saved.length === 0 ? (
          <p className="mt-1 text-slate-500">
            Nothing new{saved.duplicates ? ` (${saved.duplicates} already known)` : ''}.
          </p>
        ) : (
          <ul className="mt-2 list-disc space-y-1 pl-5 text-slate-800">
            {saved.saved.map((m) => (
              <li key={m.id}>{m.fact}</li>
            ))}
          </ul>
        )}
        <Link to="/memory" className="mt-3 inline-block text-xs text-indigo-600 hover:underline">
          Review or delete memories →
        </Link>
      </section>
    </div>
  )
}
