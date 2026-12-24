import type { UsageBucket } from '../api/types'

/** Fill in days with no spend so the time axis is continuous (bars for gaps are honest zeros). */
export function fillDays(buckets: UsageBucket[], days: number): UsageBucket[] {
  const byKey = new Map(buckets.map((b) => [b.key.slice(0, 10), b]))
  const out: UsageBucket[] = []
  const today = new Date()
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate() - i))
    const key = d.toISOString().slice(0, 10)
    out.push(byKey.get(key) ?? { key, cost_usd: 0, prompt_tokens: 0, completion_tokens: 0, calls: 0 })
  }
  return out
}

export const shortDate = (key: string) =>
  new Date(`${key}T00:00:00Z`).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })
