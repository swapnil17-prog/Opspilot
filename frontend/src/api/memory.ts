import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { MemoryCompany, MemoryItem, ModelRouting } from './types'

export const memoryKeys = {
  all: ['memories'] as const,
  companies: ['memories', 'companies'] as const,
  list: (company: string | null, q: string) => ['memories', 'list', company, q] as const,
}

export function useMemoryCompanies() {
  return useQuery({
    queryKey: memoryKeys.companies,
    queryFn: () => api<MemoryCompany[]>('/memories/companies'),
  })
}

export function useMemories(company: string | null, q: string) {
  const params = new URLSearchParams()
  if (company) params.set('company', company)
  if (q.trim()) params.set('q', q.trim())
  return useQuery({
    queryKey: memoryKeys.list(company, q.trim()),
    queryFn: () => api<MemoryItem[]>(`/memories?${params}`),
  })
}

async function del(path: string): Promise<void> {
  const r = await fetch(`/api${path}`, { method: 'DELETE' })
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
}

export function useDeleteMemory() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => del(`/memories/${id}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: memoryKeys.all }),
  })
}

export function useForgetCompany() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (company: string) => del(`/memories?company=${encodeURIComponent(company)}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: memoryKeys.all }),
  })
}

export function useModelRouting() {
  return useQuery({
    queryKey: ['models'],
    queryFn: () => api<ModelRouting>('/models'),
    staleTime: 60_000,
  })
}
