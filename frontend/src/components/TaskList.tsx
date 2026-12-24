import { Link } from 'react-router'
import { formatUsd } from '../api/observability'
import type { TaskSummary } from '../api/types'
import { StatusBadge } from './StatusBadge'

const relative = new Intl.RelativeTimeFormat('en', { numeric: 'auto', style: 'short' })

function ago(iso: string): string {
  const minutes = Math.round((Date.parse(iso) - Date.now()) / 60_000)
  if (minutes > -60) return relative.format(minutes, 'minute')
  if (minutes > -60 * 24) return relative.format(Math.round(minutes / 60), 'hour')
  return relative.format(Math.round(minutes / 1440), 'day')
}

export function TaskList({ tasks }: { tasks: TaskSummary[] }) {
  return (
    <ul className="divide-y divide-line/70">
      {tasks.map((t) => (
        <li key={t.id}>
          <Link to={`/tasks/${t.id}`} className="flex items-center gap-3 px-5 py-3 hover:bg-raised/60">
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium text-ink">{t.company ?? 'Untitled task'}</p>
              <p className="truncate text-xs text-muted">{t.prompt}</p>
            </div>
            <div className="flex shrink-0 flex-col items-end gap-1">
              <StatusBadge status={t.status} />
              <p className="text-[11px] text-faint tabular-nums">
                {t.cost_usd ? `${formatUsd(t.cost_usd)} · ` : ''}
                {ago(t.created_at)}
              </p>
            </div>
          </Link>
        </li>
      ))}
    </ul>
  )
}
