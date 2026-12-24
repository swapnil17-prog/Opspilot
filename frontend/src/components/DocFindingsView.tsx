import type { DocFindings } from '../api/types'

export function DocFindingsView({ findings }: { findings: DocFindings | null }) {
  if (!findings) return <p className="text-sm text-muted">No documents were analyzed for this run.</p>
  return (
    <div className="space-y-5">
      {findings.answers.map((a) => (
        <section key={a.question}>
          <h3 className="text-sm font-semibold text-ink">{a.question}</h3>
          <p className="mt-1 text-sm text-ink-2">{a.answer}</p>
          {a.citations.length > 0 && (
            <ul className="mt-2 space-y-1.5">
              {a.citations.map((c) => (
                <li key={c.chunk_id} className="rounded-md border-l-2 border-violet-400/30 bg-violet-400/10 px-3 py-1.5">
                  <p className="text-[11px] font-medium text-violet-300">
                    {c.filename} · page {c.page}
                  </p>
                  <p className="line-clamp-3 text-xs text-ink-2">{c.quote}</p>
                </li>
              ))}
            </ul>
          )}
        </section>
      ))}
    </div>
  )
}
