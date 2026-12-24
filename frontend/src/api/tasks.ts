import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { isActive, type DocumentInfo, type ModelRole, type Task, type TaskSummary } from './types'

const POLL_MS = 3000

export const taskKeys = {
  all: ['tasks'] as const,
  detail: (id: string, runId?: string) => (runId ? ['tasks', id, runId] : ['tasks', id]) as readonly string[],
}

export function useTasks() {
  return useQuery({
    queryKey: taskKeys.all,
    queryFn: () => api<TaskSummary[]>('/tasks?limit=20'),
    refetchInterval: (q) => (q.state.data?.some((t) => isActive(t.status)) ? POLL_MS : false),
  })
}

// Live progress comes over SSE (useRunEvents); this slow poll only keeps the status badge honest
// if the stream is interrupted.
export function useTask(id: string, runId?: string) {
  return useQuery({
    queryKey: taskKeys.detail(id, runId),
    queryFn: () => api<Task>(`/tasks/${id}${runId ? `?run_id=${runId}` : ''}`),
    refetchInterval: (q) => (isActive(q.state.data?.run?.status) ? POLL_MS : false),
  })
}

export function useCreateTask() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: {
      prompt: string
      document_ids: string[]
      budget_usd?: number
      model_overrides?: Partial<Record<ModelRole, string>>
    }) =>
      api<Task>('/tasks', { method: 'POST', body: JSON.stringify(body) }),
    onSuccess: (task) => {
      qc.setQueryData(taskKeys.detail(task.id), task)
      void qc.invalidateQueries({ queryKey: taskKeys.all, exact: true })
    },
  })
}

export function useUploadDocument() {
  return useMutation({
    mutationFn: (file: File) => {
      const form = new FormData()
      form.append('file', file)
      return api<DocumentInfo>('/documents', { method: 'POST', body: form })
    },
  })
}
