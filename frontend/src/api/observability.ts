import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import { isActive, type Trace, type UsageSummary } from './types'

export const obsKeys = {
  trace: (runId: string) => ['trace', runId] as const,
  usage: (days: number) => ['usage', days] as const,
}

/** Spans of one run. Refreshes every 2 s while the run is still going. */
export function useTrace(runId: string) {
  return useQuery({
    queryKey: obsKeys.trace(runId),
    queryFn: () => api<Trace>(`/runs/${runId}/trace`),
    refetchInterval: (q) => (isActive(q.state.data?.status) ? 2000 : false),
  })
}

export function useUsageSummary(days: number) {
  return useQuery({
    queryKey: obsKeys.usage(days),
    queryFn: () => api<UsageSummary>(`/usage/summary?days=${days}`),
  })
}

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })

/** Cents for normal sums; more digits for the fractions of a cent a single LLM call costs. */
export function formatUsd(value: number): string {
  if (value === 0) return '$0.00'
  if (Math.abs(value) >= 1) return usd.format(value)
  if (Math.abs(value) >= 0.01) return `$${value.toFixed(3)}`
  return `$${value.toFixed(Math.abs(value) < 0.0001 ? 6 : 5)}`
}

export const formatTokens = (n: number) =>
  n >= 10_000 ? `${(n / 1000).toFixed(1)}k` : n.toLocaleString('en-US')

export function formatMs(ms: number | null | undefined): string {
  if (ms == null) return '—'
  if (ms < 1) return '<1 ms'
  if (ms < 1000) return `${Math.round(ms)} ms`
  return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)} s`
}
