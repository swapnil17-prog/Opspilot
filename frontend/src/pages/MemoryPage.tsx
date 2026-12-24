import { useState } from 'react'
import { Link } from 'react-router'
import { useDeleteMemory, useForgetCompany, useMemories, useMemoryCompanies } from '../api/memory'

const CATEGORY_STYLE: Record<string, string> = {
  profile: 'bg-blue-50 text-blue-800',
  people: 'bg-violet-50 text-violet-800',
  news: 'bg-orange-50 text-orange-800',
  needs: 'bg-teal-50 text-teal-800',
  relationship: 'bg-green-50 text-green-800',
  commercial: 'bg-amber-50 text-amber-900',
}

/** Long-term memory: what OpsPilot remembers per company. Deleted facts are never recalled. */
export function MemoryPage() {
  const [company, setCompany] = useState<string | null>(null)
  const [q, setQ] = useState('')
  const companies = useMemoryCompanies()
  const memories = useMemories(company, q)
  const remove = useDeleteMemory()
  const forget = useForgetCompany()
  const selected = companies.data?.find((c) => c.company_key === company)

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Memory</h1>
        <p className="mt-1 text-sm text-slate-500">
          Durable facts the agents learned about each company. At the start of a run on the same
          company, the most relevant ones are recalled and given to the agents. Delete anything
          wrong or outdated and it won't be used again.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-[16rem_1fr]">
        <nav aria-label="Companies" className="h-fit rounded-lg border border-slate-200 bg-white p-2">
          <button
            type="button"
            onClick={() => setCompany(null)}
            aria-current={company === null ? 'true' : undefined}
            className={`flex w-full justify-between rounded-md px-2.5 py-1.5 text-left text-sm ${company === null ? 'bg-slate-100 font-medium text-slate-900' : 'text-slate-600 hover:bg-slate-50'}`}
          >
            All companies
            <span className="text-slate-400 tabular-nums">
              {companies.data?.reduce((n, c) => n + c.count, 0) ?? ''}
            </span>
          </button>
          {companies.data?.map((c) => (
            <button
              key={c.company_key}
              type="button"
              onClick={() => setCompany(c.company_key)}
              aria-current={company === c.company_key ? 'true' : undefined}
              className={`flex w-full justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-sm ${company === c.company_key ? 'bg-slate-100 font-medium text-slate-900' : 'text-slate-600 hover:bg-slate-50'}`}
            >
              <span className="truncate">{c.company}</span>
              <span className="text-slate-400 tabular-nums">{c.count}</span>
            </button>
          ))}
          {companies.data?.length === 0 && (
            <p className="px-2.5 py-2 text-xs text-slate-500">Nothing remembered yet.</p>
          )}
        </nav>

        <section className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Search facts…"
              aria-label="Search facts"
              className="w-64 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm outline-none focus:border-indigo-500"
            />
            {selected && (
              <button
                type="button"
                disabled={forget.isPending}
                onClick={() => {
                  if (window.confirm(`Forget all ${selected.count} facts about ${selected.company}? This can't be undone.`)) {
                    forget.mutate(selected.company_key, { onSuccess: () => setCompany(null) })
                  }
                }}
                className="ml-auto rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700 hover:border-rose-300 hover:text-rose-700"
              >
                Forget {selected.company}
              </button>
            )}
          </div>

          {memories.isPending && <p className="text-sm text-slate-500">Loading…</p>}
          {memories.isError && <p className="text-sm text-rose-600">{memories.error.message}</p>}
          {memories.data?.length === 0 && (
            <p className="rounded-lg border border-dashed border-slate-300 bg-white p-6 text-center text-sm text-slate-500">
              {q ? 'No facts match your search.' : 'Run a task about a company and its facts will appear here.'}
            </p>
          )}
          <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
            {memories.data?.map((m) => (
              <li key={m.id} className="flex items-start gap-3 px-4 py-3">
                <div className="min-w-0 flex-1">
                  <p className="text-sm text-slate-900">{m.fact}</p>
                  <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500">
                    <span className={`rounded px-1.5 py-0.5 text-[11px] ${CATEGORY_STYLE[m.category] ?? 'bg-slate-100 text-slate-700'}`}>
                      {m.category}
                    </span>
                    {!company && <span className="font-medium text-slate-700">{m.company}</span>}
                    <span>learned {new Date(m.created_at).toLocaleDateString()}</span>
                    {m.source_task_id && (
                      <Link to={`/tasks/${m.source_task_id}`} className="text-indigo-600 hover:underline">
                        from this run
                      </Link>
                    )}
                    <span>
                      recalled {m.recall_count}×
                    </span>
                  </p>
                </div>
                <button
                  type="button"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(m.id)}
                  aria-label={`Delete fact: ${m.fact}`}
                  className="shrink-0 rounded-md px-2 py-1 text-xs text-slate-500 hover:bg-rose-50 hover:text-rose-700"
                >
                  Delete
                </button>
              </li>
            ))}
          </ul>
          {(remove.isError || forget.isError) && (
            <p role="alert" className="text-sm text-rose-600">
              {(remove.error ?? forget.error)?.message}
            </p>
          )}
        </section>
      </div>
    </div>
  )
}
