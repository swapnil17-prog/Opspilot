import { ArrowRight, BrainCircuit, CirclePause, Paperclip } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { useRunEvents } from '../api/events'
import { Loading } from '../components/Loading'
import { useTask } from '../api/tasks'
import { useApprovals } from '../api/approvals'
import { ApprovalCard } from '../components/ApprovalCard'
import { EmailOutcomeView } from '../components/EmailOutcomeView'
import { MemoryRunView } from '../components/MemoryRunView'
import { isActive } from '../api/types'
import { ActivityFeed } from '../components/ActivityFeed'
import { CritiqueList } from '../components/CritiqueList'
import { DocFindingsView } from '../components/DocFindingsView'
import { MarkdownView } from '../components/MarkdownView'
import { PlanChecklist } from '../components/PlanChecklist'
import { StatusBadge } from '../components/StatusBadge'
import { AGENT_LABELS } from '../components/labels'
import { ResultActions } from '../components/ResultActions'
import { RunPipeline } from '../components/RunPipeline'
import { RunStats } from '../components/RunStats'
import { ReplayPanel } from '../components/ReplayPanel'

type Tab = 'result' | 'activity' | 'research' | 'inbox' | 'documents' | 'reviews' | 'memory'

/** Live run page: plan checklist + streaming agent activity + results, all driven by SSE. */
export function TaskPage() {
  const { taskId = '' } = useParams()
  const [params] = useSearchParams()
  const { data: task, isPending, isError, error } = useTask(taskId, params.get('run') ?? undefined)
  const run = task?.run
  const live = useRunEvents(run?.id, taskId)
  const approvals = useApprovals('all')
  const [chosenTab, setTab] = useState<Tab | null>(null)

  if (isPending) return <Loading />
  if (isError) return <p className="text-sm text-rose-300">{error.message}</p>

  // Prefer live SSE state; fall back to the stored result for anything not streamed.
  const stored = run?.result_data
  const status = live.status ?? run?.status ?? null
  const running = isActive(status) && !live.done
  const rawPlan = live.plan.length ? live.plan : (stored?.plan ?? [])
  // Once a run has ended, steps it never finished read as skipped rather than spinning forever.
  // A run paused for approval hasn't ended: its steps keep their state.
  const plan = running || status === 'awaiting_approval'
    ? rawPlan
    : rawPlan.map((s) =>
        s.status === 'running' || s.status === 'pending'
          ? { ...s, status: 'skipped' as const, summary: s.summary ?? 'Not finished: run stopped' }
          : s,
      )
  const result = live.result ?? run?.result_markdown ?? null
  const critiques = live.critiques.length ? live.critiques : (stored?.critiques ?? [])
  const findings = live.docFindings ?? stored?.doc_findings ?? null
  const research = live.research ?? stored?.research?.report_markdown ?? null
  const inbox = live.inbox ?? stored?.inbox ?? null
  const email = live.email ?? stored?.email ?? null
  const recalled = live.memories ?? stored?.memories ?? []
  const memorySaved = live.memorySaved ?? stored?.memory_saved ?? null
  const awaiting = status === 'awaiting_approval'
  const runApprovals = (approvals.data ?? []).filter((a) => a.run_id === run?.id)
  const pendingApproval = runApprovals.find((a) => a.status === 'pending') ?? null
  const runError = live.error ?? run?.error ?? null
  const spend = live.cost ?? (run
    ? { cost: run.cost_usd, budget: run.budget_usd, tokens: run.prompt_tokens + run.completion_tokens }
    : null)
  const tab: Tab = chosenTab ?? (result ? 'result' : 'activity')

  const tabs: { id: Tab; label: string; count?: number }[] = [
    { id: 'result', label: 'Result' },
    { id: 'activity', label: 'Activity', count: live.activity.length },
    { id: 'research', label: 'Research' },
    ...(inbox ? [{ id: 'inbox' as Tab, label: 'Inbox', count: inbox.findings.action_items.length }] : []),
    { id: 'documents', label: 'Documents', count: findings?.answers.length },
    { id: 'reviews', label: 'Reviews', count: critiques.length },
    { id: 'memory', label: 'Memory', count: recalled.length },
  ]

  return (
    <div className="space-y-6">
      <div>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight text-ink">
            {task.company ?? 'Planning…'}
          </h1>
          <StatusBadge status={status ?? null} />
          {run && (
            <Link
              to={`/runs/${run.id}/trace`}
              className="order-last ml-auto flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm font-medium text-ink-2 hover:bg-raised hover:text-ink"
            >
              View trace <ArrowRight className="size-3.5" aria-hidden />
            </Link>
          )}
          {running && live.nextWorker && live.nextWorker !== 'finalize' && (
            <span className="text-xs text-cyan-ink">
              Supervisor → {AGENT_LABELS[live.nextWorker] ?? live.nextWorker}
            </span>
          )}
        </div>
        <p className="mt-1 text-sm text-muted">{task.prompt}</p>
        {task.documents.length > 0 && (
          <p className="mt-1.5 flex items-center gap-1.5 text-xs text-muted">
            <Paperclip className="size-3.5 shrink-0" aria-hidden />
            {task.documents.map((d) => d.filename).join(', ')}
          </p>
        )}
      </div>

      <RunPipeline plan={plan} active={running} awaiting={awaiting} hasResult={Boolean(result)} />
      {run && spend && <RunStats run={run} spend={spend} running={running} exceeded={status === 'budget_exceeded'} />}
      {run && <ReplayPanel key={run.id} task={task} run={run} finished={!running} />}

      <div className="grid gap-6 lg:grid-cols-[17rem_1fr]">
        <aside className="h-fit card p-4">
          <h2 className="mb-4 text-sm font-semibold text-ink">Plan</h2>
          <PlanChecklist plan={plan} planning={running} awaiting={awaiting} />
          {recalled.length > 0 && (
            <button
              type="button"
              onClick={() => setTab('memory')}
              className="mt-4 w-full rounded-md bg-stone-400/10 px-2.5 py-2 text-left text-xs text-stone-300 hover:bg-stone-400/10"
            >
              <BrainCircuit className="mr-1.5 inline size-3.5 text-accent-ink" aria-hidden />
              Recalled {recalled.length} fact{recalled.length === 1 ? '' : 's'} about{' '}
              {task.company ?? 'this company'} from earlier runs
            </button>
          )}
          {live.routes.length > 0 && (
            <details className="mt-4 border-t border-line/70 pt-3">
              <summary className="cursor-pointer text-xs text-muted">
                Routing decisions ({live.routes.length})
              </summary>
              <ol className="mt-2 space-y-1.5">
                {live.routes.map((r, i) => (
                  <li key={i} className="text-xs text-ink-2">
                    <span className="font-medium">→ {AGENT_LABELS[r.to] ?? r.to}</span>: {r.reason}
                  </li>
                ))}
              </ol>
            </details>
          )}
        </aside>

        <section className="min-w-0 card">
          <div role="tablist" className="flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line px-3">
            {tabs.map((t) => (
              <button
                key={t.id}
                role="tab"
                aria-selected={tab === t.id}
                onClick={() => setTab(t.id)}
                className={`border-b-2 px-3 py-2.5 text-sm whitespace-nowrap ${
                  tab === t.id
                    ? 'border-accent font-medium text-ink'
                    : 'border-transparent text-muted hover:text-ink'
                }`}
              >
                {t.label}
                {t.count ? <span className="ml-1.5 text-xs text-faint">{t.count}</span> : null}
              </button>
            ))}
          </div>

          <div className="p-6" role="tabpanel">
            {pendingApproval && (
              <div className="mb-6 rounded-xl border border-amber-400/30 bg-amber-400/5 p-3">
                <p className="mb-3 flex items-start gap-2 px-1 pt-1 text-sm font-medium text-amber-200">
                  <CirclePause className="mt-0.5 size-4 shrink-0" aria-hidden />
                  The run is paused until you decide. It will continue from here, even after a
                  server restart.
                </p>
                <ApprovalCard approval={pendingApproval} showTask={false} />
              </div>
            )}
            {status === 'budget_exceeded' && (
              <div role="alert" className="mb-4 rounded-md bg-orange-400/10 p-3 text-sm text-orange-300">
                <p className="font-medium">$ Stopped: budget reached</p>
                <p className="mt-1 break-words">{runError}</p>
                <p className="mt-1 text-xs">
                  No further LLM calls were made. Anything finished before the stop is kept below.
                </p>
              </div>
            )}
            {status === 'failed' && runError && (
              <div role="alert" className="mb-4 rounded-md bg-rose-400/10 p-3 text-sm text-rose-300">
                <p className="font-medium">The run failed</p>
                <p className="mt-1 break-words">{runError}</p>
              </div>
            )}
            {tab === 'result' && result && <ResultActions markdown={result} name={task.company ?? 'result'} />}
            {tab === 'result' && email && <EmailOutcomeView email={email} />}
            {tab === 'result' &&
              (result ? (
                <MarkdownView>{result}</MarkdownView>
              ) : (
                <p className="text-sm text-muted">
                  {running ? 'The result will appear here when the agents finish.' : 'No result.'}
                </p>
              ))}
            {tab === 'activity' && <ActivityFeed items={live.activity} live={running} />}
            {tab === 'research' &&
              (research ? (
                <MarkdownView>{research}</MarkdownView>
              ) : (
                <p className="text-sm text-muted">No research yet.</p>
              ))}
            {tab === 'inbox' && inbox && <MarkdownView>{inbox.markdown}</MarkdownView>}
            {tab === 'documents' && <DocFindingsView findings={findings} />}
            {tab === 'memory' && (
              <MemoryRunView recalled={recalled} saved={memorySaved} company={task.company} />
            )}
            {tab === 'reviews' && <CritiqueList critiques={critiques} />}
          </div>
        </section>
      </div>
    </div>
  )
}
