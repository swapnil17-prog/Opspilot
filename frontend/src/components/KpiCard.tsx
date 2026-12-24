import type { LucideIcon } from 'lucide-react'

/** One headline number. `icon` is decoration; the label carries the meaning. */
export function KpiCard({ label, value, sub, icon: Icon }: { label: string; value: string; sub?: string; icon?: LucideIcon }) {
  return (
    <div className="card p-4">
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs font-medium text-muted">{label}</p>
        {Icon && (
          <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-lg bg-accent/15 text-accent-ink">
            <Icon className="size-4" />
          </span>
        )}
      </div>
      <p className="mt-1 text-2xl font-semibold tracking-tight text-ink tabular-nums">{value}</p>
      {sub && <p className="mt-0.5 text-xs text-muted tabular-nums">{sub}</p>}
    </div>
  )
}
