import { useModelRouting } from '../api/memory'
import type { ModelRole } from '../api/types'

const ROLE_LABEL: Record<ModelRole, string> = {
  fast: 'Fast (planner, researcher, critic…)',
  long_context: 'Long context (doc analyst)',
  writer: 'Writer (proposal, email)',
}

/** Optional per-run model choice. Empty = the router's choice from config. */
export function ModelPicker({
  value,
  onChange,
}: {
  value: Partial<Record<ModelRole, string>>
  onChange: (v: Partial<Record<ModelRole, string>>) => void
}) {
  const routing = useModelRouting()
  if (!routing.data) return null
  const roles = Object.keys(routing.data.roles) as ModelRole[]
  return (
    <details className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs">
      <summary className="cursor-pointer text-slate-600">
        Models{Object.keys(value).length ? ` · ${Object.keys(value).length} overridden` : ' · from config'}
      </summary>
      <div className="mt-2 grid gap-2 sm:grid-cols-3">
        {roles.map((role) => {
          const r = routing.data.roles[role]
          return (
            <label key={role} className="block">
              <span className="text-slate-500">{ROLE_LABEL[role] ?? role}</span>
              <select
                value={value[role] ?? ''}
                onChange={(e) => {
                  const next = { ...value }
                  if (e.target.value) next[role] = e.target.value
                  else delete next[role]
                  onChange(next)
                }}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800 outline-none focus:border-indigo-500"
              >
                <option value="">Default: {r.selected ?? 'none available'}</option>
                {value[role] && !r.candidates.some((c) => c.spec === value[role]) && (
                  <option value={value[role]}>{value[role]}</option>
                )}
                {r.candidates.map((c) => (
                  <option key={c.spec} value={c.spec} disabled={!c.usable}>
                    {c.spec}
                    {c.usable ? '' : ` (${c.reason})`}
                  </option>
                ))}
              </select>
            </label>
          )
        })}
      </div>
      <p className="mt-2 text-[11px] text-slate-400">
        Routing and prices live in <code>config/llm.toml</code>. A model whose provider has no API
        key falls back to the next candidate.
      </p>
    </details>
  )
}
