import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { taskKeys } from './tasks'
import { isActive, type Checkpoint, type Comparison, type ModelOverrides, type RunBrief } from './types'

export function useCheckpoints(runId: string, enabled: boolean) {
  return useQuery({
    queryKey: ['checkpoints', runId],
    queryFn: () => api<Checkpoint[]>(`/runs/${runId}/checkpoints`),
    enabled,
    staleTime: Infinity, // a finished run's checkpoints don't change
  })
}

export function useReplay(runId: string, taskId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: { checkpoint_id: string | null; model_overrides: ModelOverrides | null }) =>
      api<RunBrief>(`/runs/${runId}/replay`, { method: 'POST', body: JSON.stringify(body) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: taskKeys.detail(taskId) }),
  })
}

/** Two runs of one task. Refreshes while either is still going. */
export function useComparison(a: string, b: string) {
  return useQuery({
    queryKey: ['compare', a, b],
    queryFn: () => api<Comparison>(`/runs/${a}/compare?with=${b}`),
    refetchInterval: (q) =>
      isActive(q.state.data?.a.run.status) || isActive(q.state.data?.b.run.status) ? 2000 : false,
  })
}
