import type { DocFindings } from '../api/types'

export function DocFindingsView({ findings }: { findings: DocFindings | null }) {
  if (!findings) return <p className="text-sm text-slate-500">No documents were analyzed for this run.</p>
  return (
    <div className="space-y-5">
      {findings.answers.map((a) => (
        <section key={a.question}>
          <h3 className="text-sm font-semibold text-slate-900">{a.question}</h3>
          <p className="mt-1 text-sm text-slate-700">{a.answer}</p>
          {a.citations.length > 0 && (
            <ul className="mt-2 space-y-1.5">
              {a.citations.map((c) => (
                <li key={c.chunk_id} className="rounded-md border-l-2 border-violet-300 bg-violet-50/50 px-3 py-1.5">
                  <p className="text-[11px] font-medium text-violet-800">
                    {c.filename} · page {c.page}
                  </p>
                  <p className="line-clamp-3 text-xs text-slate-600">{c.quote}</p>
                </li>
              ))}
            </ul>
          )}
        </section>
      ))}
    </div>
  )
}
