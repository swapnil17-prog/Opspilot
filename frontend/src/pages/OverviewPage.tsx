import { ArrowRight, CircleCheck, CirclePause, Coins, Cpu, FlaskConical, Play, Plus } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useApprovals } from '../api/approvals'
import { useModelRouting } from '../api/memory'
import { formatTokens, formatUsd, useUsageSummary } from '../api/observability'
import { useTasks } from '../api/tasks'
import type { UsageBucket } from '../api/types'
import { AgentIcon } from '../components/AgentIcon'
import { AXIS, AXIS_LINE, GRID, SERIES } from '../components/chartTheme'
import { KpiCard } from '../components/KpiCard'
import { agentLabel } from '../components/labels'
import { Loading } from '../components/Loading'
import { PageHeader } from '../components/PageHeader'
import { TaskList } from '../components/TaskList'
import { fillDays, shortDate } from '../components/usageDays'

const DAYS = 30
const TEAM = ['supervisor', 'researcher', 'inbox_analyst', 'doc_analyst', 'writer', 'critic', 'emailer', 'memory']
const JOB: Record<string, string> = {
  supervisor: 'Plans the task and routes each step',
  researcher: 'Searches the web and profiles the company',
  inbox_analyst: 'Finds open requests in email',
  doc_analyst: 'Answers questions from your files',
  writer: 'Drafts the proposal',
  critic: 'Scores drafts and asks for revisions',
  emailer: 'Drafts the email you approve',
  memory: 'Saves and recalls company facts',
}

function Panel({ title, link, children, className = '' }: { title: string; link?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`card flex min-w-0 flex-col ${className}`}>
      <div className="flex items-center justify-between gap-3 px-5 pt-4 pb-3">
        <h2 className="text-sm font-semibold text-ink">{title}</h2>
        {link}
      </div>
      {children}
    </section>
  )
}

function MoreLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link to={to} className="flex items-center gap-1 text-xs font-medium text-accent-ink hover:text-ink">
      {children} <ArrowRight className="size-3" aria-hidden />
    </Link>
  )
}

/** Home: what needs attention, what ran lately, what it cost, and the agent team. */
export function OverviewPage() {
  const tasks = useTasks()
  const usage = useUsageSummary(DAYS)
  const pending = useApprovals('pending')
  const waiting = pending.data?.length ?? 0

  const list = tasks.data ?? []
  const finished = list.filter((t) => t.status === 'succeeded' || t.status === 'failed' || t.status === 'budget_exceeded')
  const completed = finished.filter((t) => t.status === 'succeeded').length
  const u = usage.data

  return (
    <div className="space-y-6">
      <PageHeader title="Overview" description="Your agent team, its recent work, and what needs a decision from you.">
        <Link to="/evals" className="flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm font-medium text-ink-2 hover:bg-raised hover:text-ink">
          <FlaskConical className="size-4" aria-hidden /> Run evals
        </Link>
        <Link to="/new" className="btn-primary flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium">
          <Plus className="size-4" aria-hidden /> Start a task
        </Link>
      </PageHeader>

      {waiting > 0 && (
        <Link
          to="/approvals"
          className="flex items-center gap-3 rounded-xl border border-amber-400/30 bg-amber-400/10 px-4 py-3 text-sm text-amber-200 hover:bg-amber-400/15"
        >
          <CirclePause className="size-5 shrink-0" aria-hidden />
          <span>
            <span className="font-medium">
              {waiting} {waiting === 1 ? 'run is' : 'runs are'} paused for your approval.
            </span>{' '}
            Nothing is sent until you decide.
          </span>
          <ArrowRight className="ml-auto size-4 shrink-0" aria-hidden />
        </Link>
      )}

      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        <KpiCard icon={Play} label="Runs" value={u ? String(u.runs) : '—'} sub={`last ${DAYS} days, evals included`} />
        <KpiCard
          icon={CircleCheck}
          label="Completed"
          value={finished.length ? `${Math.round((completed / finished.length) * 100)}%` : '—'}
          sub={finished.length ? `${completed} of the last ${finished.length} finished tasks` : 'no finished tasks yet'}
        />
        <KpiCard
          icon={Cpu}
          label="Tokens"
          value={u ? formatTokens(u.prompt_tokens + u.completion_tokens) : '—'}
          sub={u ? `${u.calls.toLocaleString('en-US')} LLM calls, last ${DAYS} days` : undefined}
        />
        <KpiCard
          icon={Coins}
          label="LLM spend"
          value={u ? formatUsd(u.total_cost_usd) : '—'}
          sub={u?.runs ? `${formatUsd(u.total_cost_usd / u.runs)} per run` : undefined}
        />
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Panel title="Recent tasks" link={<MoreLink to="/new">New task</MoreLink>}>
          {tasks.isPending && <div className="px-5 pb-5"><Loading /></div>}
          {tasks.isError && <p className="px-5 pb-5 text-sm text-rose-300">{tasks.error.message}</p>}
          {tasks.data?.length === 0 && (
            <p className="px-5 pb-6 text-sm text-muted">
              No tasks yet. <Link to="/new" className="text-accent-ink hover:underline">Start your first one</Link>.
            </p>
          )}
          <TaskList tasks={list.slice(0, 6)} />
        </Panel>

        <Panel title="LLM calls per day" link={<MoreLink to="/usage">Usage</MoreLink>}>
          <div className="h-72 flex-auto px-3 pb-4">
            {u && u.calls > 0 ? (
              <ActivityChart rows={fillDays(u.by_day, DAYS)} />
            ) : (
              <p className="px-2 text-sm text-muted">{usage.isError ? usage.error.message : usage.isPending ? 'Loading…' : 'No activity yet.'}</p>
            )}
          </div>
        </Panel>
      </div>

      <Team usage={u?.by_agent ?? []} />
    </div>
  )
}

function ActivityChart({ rows }: { rows: UsageBucket[] }) {
  return (
    <ResponsiveContainer width="100%" height="100%">
      <AreaChart data={rows} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
        <defs>
          <linearGradient id="calls" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor={SERIES[0]} stopOpacity={0.4} />
            <stop offset="1" stopColor={SERIES[0]} stopOpacity={0} />
          </linearGradient>
        </defs>
        <CartesianGrid vertical={false} stroke={GRID} />
        <XAxis dataKey="key" tickFormatter={shortDate} tick={AXIS} tickLine={false} axisLine={AXIS_LINE} minTickGap={32} />
        <YAxis allowDecimals={false} tick={AXIS} tickLine={false} axisLine={false} width={40} />
        <Tooltip
          cursor={{ stroke: '#838dad', strokeDasharray: '3 3' }}
          content={(p) => {
            const b = p.active ? (p.payload as unknown as { payload: UsageBucket }[])?.[0]?.payload : undefined
            return b ? (
              <div className="rounded-lg border border-line-strong bg-raised p-2.5 text-xs shadow-pop">
                <p className="font-medium text-ink">{shortDate(b.key)}</p>
                <p className="mt-0.5 text-ink-2 tabular-nums">
                  {b.calls} calls · {formatUsd(b.cost_usd)}
                </p>
              </div>
            ) : null
          }}
        />
        <Area isAnimationActive={false} dataKey="calls" name="LLM calls" type="monotone" stroke={SERIES[0]} strokeWidth={2} fill="url(#calls)" activeDot={{ r: 4, stroke: '#111629', strokeWidth: 2 }} />
      </AreaChart>
    </ResponsiveContainer>
  )
}

function Team({ usage }: { usage: UsageBucket[] }) {
  const routing = useModelRouting().data
  const calls = new Map(usage.map((b) => [b.key, b.calls]))
  return (
    <section aria-labelledby="team-h">
      <h2 id="team-h" className="mb-3 text-sm font-semibold text-ink">
        Agent team
      </h2>
      <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {TEAM.map((agent) => {
          const role = routing?.agents[agent === 'supervisor' ? 'planner' : agent]
          const model = role ? routing?.roles[role]?.selected : null
          return (
            <li key={agent} className="card p-4">
              <div className="flex items-center gap-3">
                <AgentIcon agent={agent} />
                <div className="min-w-0">
                  <p className="text-sm font-medium text-ink">{agentLabel(agent)}</p>
                  <p className="text-xs text-muted tabular-nums">{calls.get(agent) ?? 0} calls in {DAYS} days</p>
                </div>
              </div>
              <p className="mt-3 text-xs text-ink-2">{JOB[agent]}</p>
              <p className="mt-2 truncate font-mono text-[11px] text-faint" title={model ?? undefined}>
                {model ?? 'No model available'}
              </p>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
