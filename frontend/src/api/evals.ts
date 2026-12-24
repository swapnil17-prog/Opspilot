import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { EvalRunDetail, EvalRunSummary, EvalSuite, ModelOverrides } from './types'

const POLL_MS = 2000

export function useEvalSuite() {
  return useQuery({ queryKey: ['evals', 'suite'], queryFn: () => api<EvalSuite>('/evals/suite') })
}

export function useEvalRuns() {
  return useQuery({
    queryKey: ['evals', 'runs'],
    queryFn: () => api<EvalRunSummary[]>('/evals/runs'),
    refetchInterval: (q) => (q.state.data?.some((r) => r.status === 'running') ? POLL_MS : false),
  })
}

export function useEvalRun(id: string | null) {
  return useQuery({
    queryKey: ['evals', 'run', id],
    queryFn: () => api<EvalRunDetail>(`/evals/runs/${id}`),
    enabled: id !== null,
    refetchInterval: (q) => (q.state.data?.status === 'running' ? POLL_MS : false),
  })
}

export function useStartEvalRun() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: { label?: string; categories: string[]; model_overrides: ModelOverrides }) =>
      api<EvalRunDetail>('/evals/runs', { method: 'POST', body: JSON.stringify(body) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['evals', 'runs'] }),
  })
}
