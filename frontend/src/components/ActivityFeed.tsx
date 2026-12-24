import { useEffect, useRef } from 'react'
import type { ActivityItem } from '../api/events'
import { AGENT_COLORS, AGENT_LABELS } from './labels'

export function ActivityFeed({ items, live }: { items: ActivityItem[]; live: boolean }) {
  const end = useRef<HTMLLIElement>(null)
  useEffect(() => {
    if (live) end.current?.scrollIntoView({ block: 'nearest' })
  }, [items.length, live])

  if (items.length === 0) return <p className="text-sm text-slate-500">Waiting for the agents…</p>
  return (
    <ol className="max-h-[32rem] space-y-2 overflow-y-auto pr-1" aria-live="polite">
      {items.map((item) => (
        <li key={item.seq} className="flex items-start gap-2 text-sm">
          <span
            className={`mt-0.5 shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium ${AGENT_COLORS[item.agent] ?? 'bg-slate-100'}`}
          >
            {AGENT_LABELS[item.agent] ?? item.agent}
          </span>
          <span className={item.level === 'error' ? 'text-rose-700' : 'text-slate-700'}>{item.message}</span>
        </li>
      ))}
      {live && (
        <li ref={end} className="flex items-center gap-2 text-xs text-slate-400">
          <span className="size-1.5 animate-pulse rounded-full bg-indigo-500" /> working
        </li>
      )}
    </ol>
  )
}
