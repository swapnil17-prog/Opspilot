import { useState } from 'react'
import { Link } from 'react-router'
import { useDeleteMemory, useForgetCompany, useMemories, useMemoryCompanies } from '../api/memory'
import { Loading } from '../components/Loading'
import { PageHeader } from '../components/PageHeader'

const CATEGORY_STYLE: Record<string, string> = {
  profile: 'bg-blue-400/10 text-blue-300',
  people: 'bg-violet-400/10 text-violet-300',
  news: 'bg-orange-400/10 text-orange-300',
  needs: 'bg-teal-400/10 text-teal-300',
  relationship: 'bg-green-400/10 text-green-300',
  commercial: 'bg-amber-400/10 text-amber-300',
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
      <PageHeader title="Memory" description="Durable facts the agents learned about each company. At the start of a run on the same company, the most relevant ones are recalled and given to the agents. Delete anything wrong or outdated and it won't be used again." />

      <div className="grid gap-6 lg:grid-cols-[16rem_1fr]">
        <nav aria-label="Companies" className="h-fit card p-2">
          <button
            type="button"
            onClick={() => setCompany(null)}
            aria-current={company === null ? 'true' : undefined}
            className={`flex w-full justify-between rounded-md px-2.5 py-1.5 text-left text-sm ${company === null ? 'bg-raised font-medium text-ink' : 'text-ink-2 hover:bg-raised'}`}
          >
            All companies
            <span className="text-faint tabular-nums">
              {companies.data?.reduce((n, c) => n + c.count, 0) ?? ''}
            </span>
          </button>
          {companies.data?.map((c) => (
            <button
              key={c.company_key}
              type="button"
              onClick={() => setCompany(c.company_key)}
              aria-current={company === c.company_key ? 'true' : undefined}
              className={`flex w-full justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-sm ${company === c.company_key ? 'bg-raised font-medium text-ink' : 'text-ink-2 hover:bg-raised'}`}
            >
              <span className="truncate">{c.company}</span>
              <span className="text-faint tabular-nums">{c.count}</span>
            </button>
          ))}
          {companies.data?.length === 0 && (
            <p className="px-2.5 py-2 text-xs text-muted">Nothing remembered yet.</p>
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
              className="w-64 rounded-md border border-line-strong bg-field px-2.5 py-1.5 text-sm outline-none focus:border-accent"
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
                className="ml-auto rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm text-ink-2 hover:border-rose-400/30 hover:text-rose-300"
              >
                Forget {selected.company}
              </button>
            )}
          </div>

          {memories.isPending && <Loading />}
          {memories.isError && <p className="text-sm text-rose-300">{memories.error.message}</p>}
          {memories.data?.length === 0 && (
            <p className="rounded-lg border border-dashed border-line-strong bg-surface p-6 text-center text-sm text-muted">
              {q ? 'No facts match your search.' : 'Run a task about a company and its facts will appear here.'}
            </p>
          )}
          <ul className="divide-y divide-line/70 card">
            {memories.data?.map((m) => (
              <li key={m.id} className="flex items-start gap-3 px-4 py-3">
                <div className="min-w-0 flex-1">
                  <p className="text-sm text-ink">{m.fact}</p>
                  <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
                    <span className={`rounded px-1.5 py-0.5 text-[11px] ${CATEGORY_STYLE[m.category] ?? 'bg-raised text-ink-2'}`}>
                      {m.category}
                    </span>
                    {!company && <span className="font-medium text-ink-2">{m.company}</span>}
                    <span>learned {new Date(m.created_at).toLocaleDateString()}</span>
                    {m.source_task_id && (
                      <Link to={`/tasks/${m.source_task_id}`} className="text-accent-ink hover:underline">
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
                  className="shrink-0 rounded-md px-2 py-1 text-xs text-muted hover:bg-rose-400/10 hover:text-rose-300"
                >
                  Delete
                </button>
              </li>
            ))}
          </ul>
          {(remove.isError || forget.isError) && (
            <p role="alert" className="text-sm text-rose-300">
              {(remove.error ?? forget.error)?.message}
            </p>
          )}
        </section>
      </div>
    </div>
  )
}
