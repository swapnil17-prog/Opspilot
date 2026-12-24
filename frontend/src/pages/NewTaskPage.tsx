import { useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router'
import { useCreateTask, useTasks, useUploadDocument } from '../api/tasks'
import { formatUsd } from '../api/observability'
import type { DocumentInfo } from '../api/types'
import { StatusBadge } from '../components/StatusBadge'
import { ModelPicker } from '../components/ModelPicker'
import type { ModelRole } from '../api/types'

const TEMPLATES = [
  { label: 'Pitch prep', prompt: 'Prepare me for a pitch to Acme Corp' },
  {
    label: 'Pitch + follow-up email',
    prompt: 'Prepare me for a pitch to Acme Corp and send a follow-up email to their team',
  },
  { label: 'RFP response', prompt: 'Draft a proposal responding to the attached RFP from Acme Corp' },
  { label: 'Account research', prompt: 'Research Globex: products, leadership and recent news' },
]

interface Attachment {
  key: string
  name: string
  doc?: DocumentInfo
  error?: string
}

export function NewTaskPage() {
  const [prompt, setPrompt] = useState('')
  const [budget, setBudget] = useState('')
  const [models, setModels] = useState<Partial<Record<ModelRole, string>>>({})
  const [files, setFiles] = useState<Attachment[]>([])
  const fileInput = useRef<HTMLInputElement>(null)
  const navigate = useNavigate()
  const create = useCreateTask()
  const upload = useUploadDocument()
  const tasks = useTasks()

  const uploading = files.some((f) => !f.doc && !f.error)
  const ready = files.flatMap((f) => (f.doc ? [f.doc.id] : []))

  const onFiles = (e: ChangeEvent<HTMLInputElement>) => {
    for (const file of Array.from(e.target.files ?? [])) {
      const key = `${file.name}-${crypto.randomUUID()}`
      setFiles((prev) => [...prev, { key, name: file.name }])
      // mutateAsync, not mutate(): per-call mutate callbacks only fire for the latest call,
      // so with several files picked at once the earlier ones would never resolve.
      upload.mutateAsync(file).then(
        (doc) => setFiles((prev) => prev.map((f) => (f.key === key ? { ...f, doc } : f))),
        (err: Error) =>
          setFiles((prev) => prev.map((f) => (f.key === key ? { ...f, error: err.message } : f))),
      )
    }
    e.target.value = ''
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    create.mutate(
      {
        prompt: prompt.trim(),
        document_ids: ready,
        ...(budget ? { budget_usd: Number(budget) } : {}),
        ...(Object.keys(models).length ? { model_overrides: models } : {}),
      },
      { onSuccess: (task) => navigate(`/tasks/${task.id}`) },
    )
  }

  return (
    <div className="grid gap-8 lg:grid-cols-[1fr_20rem]">
      <section>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">New task</h1>
        <p className="mt-1 text-sm text-slate-500">
          A supervisor plans the work and hands it to a Researcher, a Doc analyst (for files you
          attach), a Writer and a Critic who sends drafts back until they meet the bar.
        </p>

        <form onSubmit={submit} className="mt-6 space-y-3">
          <label htmlFor="prompt" className="sr-only">
            Task
          </label>
          <textarea
            id="prompt"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            rows={4}
            placeholder="Prepare me for a pitch to Acme Corp"
            className="w-full resize-y rounded-lg border border-slate-300 bg-white p-3 text-sm shadow-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20"
          />

          {files.length > 0 && (
            <ul className="flex flex-wrap gap-2" aria-label="Attached files">
              {files.map((f) => (
                <li
                  key={f.key}
                  className={`flex items-center gap-2 rounded-md border px-2.5 py-1 text-xs ${
                    f.error ? 'border-rose-200 bg-rose-50 text-rose-800' : 'border-slate-200 bg-white text-slate-700'
                  }`}
                >
                  <span className="max-w-48 truncate font-medium">{f.name}</span>
                  <span className="text-slate-400">
                    {f.error ? f.error : f.doc ? `${f.doc.page_count} pages` : 'uploading…'}
                  </span>
                  <button
                    type="button"
                    aria-label={`Remove ${f.name}`}
                    onClick={() => setFiles((prev) => prev.filter((x) => x.key !== f.key))}
                    className="text-slate-400 hover:text-slate-700"
                  >
                    ✕
                  </button>
                </li>
              ))}
            </ul>
          )}

          <div className="flex flex-wrap items-center gap-2">
            {TEMPLATES.map((t) => (
              <button
                key={t.label}
                type="button"
                onClick={() => setPrompt(t.prompt)}
                className="rounded-full border border-slate-200 bg-white px-3 py-1 text-xs text-slate-600 hover:border-indigo-300 hover:text-indigo-700"
              >
                {t.label}
              </button>
            ))}
            <input
              ref={fileInput}
              type="file"
              accept=".pdf,.txt,.md,application/pdf,text/plain,text/markdown"
              multiple
              onChange={onFiles}
              className="hidden"
              aria-label="Attach files"
            />
            <button
              type="button"
              onClick={() => fileInput.current?.click()}
              className="rounded-full border border-dashed border-slate-300 bg-white px-3 py-1 text-xs text-slate-600 hover:border-indigo-300 hover:text-indigo-700"
            >
              📎 Attach PDF
            </button>
            <label className="ml-auto flex items-center gap-1.5 text-xs text-slate-500">
              Budget $
              <input
                type="number"
                min="0.0001"
                max="100"
                step="any"
                inputMode="decimal"
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
                placeholder="0.50"
                aria-label="Budget in US dollars (optional)"
                className="w-20 rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800 outline-none focus:border-indigo-500"
              />
            </label>
            <button
              type="submit"
              disabled={prompt.trim().length < 3 || create.isPending || uploading}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-sm hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {uploading ? 'Uploading…' : create.isPending ? 'Starting…' : 'Run task'}
            </button>
          </div>
          <ModelPicker value={models} onChange={setModels} />
          {create.isError && (
            <p role="alert" className="text-sm text-rose-600">
              {create.error.message}
            </p>
          )}
        </form>
      </section>

      <aside>
        <h2 className="text-sm font-semibold text-slate-900">Recent tasks</h2>
        {tasks.isPending && <p className="mt-3 text-sm text-slate-500">Loading…</p>}
        {tasks.isError && <p className="mt-3 text-sm text-rose-600">{tasks.error.message}</p>}
        {tasks.data?.length === 0 && <p className="mt-3 text-sm text-slate-500">No tasks yet.</p>}
        <ul className="mt-3 divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
          {tasks.data?.map((t) => (
            <li key={t.id}>
              <Link to={`/tasks/${t.id}`} className="block px-3 py-2.5 hover:bg-slate-50">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-medium text-slate-800">
                    {t.company ?? 'Untitled'}
                  </span>
                  <StatusBadge status={t.status} />
                </div>
                <p className="flex justify-between gap-2 text-xs text-slate-500">
                  <span className="truncate">{t.prompt}</span>
                  {t.cost_usd ? <span className="shrink-0 tabular-nums">{formatUsd(t.cost_usd)}</span> : null}
                </p>
              </Link>
            </li>
          ))}
        </ul>
      </aside>
    </div>
  )
}
