import { useEffect, useRef } from 'react'
import type { ActivityItem } from '../api/events'
import { AGENT_COLORS, agentLabel } from './labels'

/** Live log of what the agents are doing, newest at the bottom. */
export function ActivityFeed({ items, live }: { items: ActivityItem[]; live: boolean }) {
  const log = useRef<HTMLOListElement>(null)
  useEffect(() => {
    // Scroll the log itself, not the page, so the pipeline above stays in view.
    if (live) log.current?.scrollTo({ top: log.current.scrollHeight })
  }, [items.length, live])

  if (items.length === 0) return <p className="text-sm text-muted">{live ? 'Waiting for the agents…' : 'No activity recorded.'}</p>
  return (
    <ol ref={log} className="max-h-[34rem] overflow-y-auto rounded-xl border border-line bg-field py-2 text-[13px]" aria-live="polite">
      {items.map((item, i) => (
        <li key={item.seq} className="flex animate-rise items-start gap-3 px-4 py-1.5 hover:bg-raised/50">
          <span aria-hidden className="w-5 shrink-0 pt-0.5 text-right font-mono text-[11px] text-faint tabular-nums">
            {i + 1}
          </span>
          <span
            className={`w-24 shrink-0 truncate rounded-md px-1.5 py-0.5 text-center text-[11px] font-medium ${AGENT_COLORS[item.agent] ?? 'bg-raised'}`}
          >
            {agentLabel(item.agent)}
          </span>
          <span className={`min-w-0 break-words ${item.level === 'error' ? 'text-rose-300' : 'text-ink-2'}`}>{item.message}</span>
        </li>
      ))}
      {live && (
        <li className="flex items-center gap-2 px-4 py-2 pl-12 text-xs text-cyan-ink">
          <span className="size-1.5 animate-pulse rounded-full bg-current" /> Working
        </li>
      )}
    </ol>
  )
}
