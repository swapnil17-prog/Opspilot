import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { taskKeys } from './tasks'
import type { Approval, EmailArgs, GoogleStatus } from './types'

export const approvalKeys = {
  list: (status: 'pending' | 'decided' | 'all') => ['approvals', status] as const,
  all: ['approvals'] as const,
}

/** Pending approvals refresh every 5 s so the nav badge and inbox notice new requests. */
export function useApprovals(status: 'pending' | 'decided' | 'all' = 'all') {
  return useQuery({
    queryKey: approvalKeys.list(status),
    queryFn: () => api<Approval[]>(`/approvals?status=${status}`),
    refetchInterval: status === 'pending' ? 5000 : false,
  })
}

export type DecisionInput =
  | { action: 'approve'; id: string; comment?: string }
  | { action: 'reject'; id: string; comment?: string }
  | { action: 'edit'; id: string; comment?: string; args: Partial<EmailArgs> }

export function useDecideApproval() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ action, id, ...body }: DecisionInput) =>
      api<Approval>(`/approvals/${id}/${action}`, { method: 'POST', body: JSON.stringify(body) }),
    onSuccess: (approval) => {
      void qc.invalidateQueries({ queryKey: approvalKeys.all })
      void qc.invalidateQueries({ queryKey: taskKeys.detail(approval.task_id) })
      void qc.invalidateQueries({ queryKey: taskKeys.all, exact: true })
    },
  })
}

export const googleKeys = { status: ['integrations', 'google'] as const }

export function useGoogleStatus() {
  return useQuery({
    queryKey: googleKeys.status,
    queryFn: () => api<GoogleStatus>('/integrations/google'),
  })
}

/** Starts Google's consent screen for one grant (read-only, or sending). */
export function useConnectGoogle() {
  return useMutation({
    mutationFn: (purpose: 'gmail_read' | 'gmail_send') =>
      api<{ url: string }>(`/integrations/google/authorize?purpose=${purpose}`),
    onSuccess: ({ url }) => window.location.assign(url),
  })
}

export function useDisconnectGoogle() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (purpose: 'gmail_read' | 'gmail_send') =>
      fetch(`/api/integrations/google/${purpose}`, { method: 'DELETE' }).then((r) => {
        if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: googleKeys.status }),
  })
}
