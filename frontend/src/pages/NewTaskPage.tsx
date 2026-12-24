import { Building2, FileText, Mail, Paperclip, Play, Presentation, X } from 'lucide-react'
import { useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { useCreateTask, useTasks, useUploadDocument } from '../api/tasks'
import type { DocumentInfo } from '../api/types'
import { Loading } from '../components/Loading'
import { PageHeader } from '../components/PageHeader'
import { TaskList } from '../components/TaskList'
import { ModelPicker } from '../components/ModelPicker'
import type { ModelRole } from '../api/types'

const TEMPLATES = [
  { label: 'Pitch prep', icon: Presentation, prompt: 'Prepare me for a pitch to Acme Corp' },
  {
    label: 'Pitch and follow-up email',
    icon: Mail,
    prompt: 'Prepare me for a pitch to Acme Corp and send a follow-up email to their team',
  },
  { label: 'RFP response', icon: FileText, prompt: 'Draft a proposal responding to the attached RFP from Acme Corp' },
  { label: 'Account research', icon: Building2, prompt: 'Research Globex: products, leadership and recent news' },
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
    <div className="space-y-6">
      <PageHeader
        title="New task"
        description="Describe the outcome you want. The supervisor plans the steps, picks the agents and shows its work."
      />
      <div className="grid gap-6 xl:grid-cols-[1fr_24rem]">
        <form onSubmit={submit} className="space-y-4">
          <div className="card focus-within:border-accent focus-within:shadow-[0_0_32px_-12px_rgb(139_92_246/0.7)]">
            <label htmlFor="prompt" className="sr-only">
              Task
            </label>
            <textarea
              id="prompt"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              rows={5}
              placeholder="Prepare me for a pitch to Acme Corp"
              className="block w-full resize-y bg-transparent px-5 pt-4 pb-2 text-base text-ink outline-none"
            />
            {files.length > 0 && (
              <ul className="flex flex-wrap gap-2 px-5 pb-3" aria-label="Attached files">
                {files.map((f) => (
                  <li
                    key={f.key}
                    className={`flex items-center gap-2 rounded-lg border px-2.5 py-1 text-xs ${
                      f.error ? 'border-rose-400/30 bg-rose-400/10 text-rose-300' : 'border-line-strong bg-raised text-ink-2'
                    }`}
                  >
                    <span className="max-w-48 truncate font-medium">{f.name}</span>
                    <span className={f.error ? '' : 'text-muted'}>
                      {f.error ? f.error : f.doc ? `${f.doc.page_count} pages` : 'uploading…'}
                    </span>
                    <button
                      type="button"
                      aria-label={`Remove ${f.name}`}
                      onClick={() => setFiles((prev) => prev.filter((x) => x.key !== f.key))}
                      className="text-muted hover:text-ink"
                    >
                      <X className="size-3.5" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <div className="flex flex-wrap items-center gap-3 border-t border-line px-4 py-3">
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
                className="flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-sm text-muted hover:bg-raised hover:text-ink"
              >
                <Paperclip className="size-4" aria-hidden /> Attach files
              </button>
              <label className="flex items-center gap-2 text-sm text-muted">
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
                  className="w-20 rounded-lg border border-line-strong bg-field px-2 py-1 text-sm text-ink outline-none focus:border-accent"
                />
              </label>
              <button
                type="submit"
                disabled={prompt.trim().length < 3 || create.isPending || uploading}
                className="btn-primary ml-auto flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Play className="size-4" aria-hidden />
                {uploading ? 'Uploading…' : create.isPending ? 'Starting…' : 'Run task'}
              </button>
            </div>
          </div>
          {create.isError && (
            <p role="alert" className="text-sm text-rose-300">
              {create.error.message}
            </p>
          )}
          <ModelPicker value={models} onChange={setModels} />

          <section aria-labelledby="templates-h" className="pt-2">
            <h2 id="templates-h" className="mb-3 text-sm font-semibold text-ink">
              Start from a template
            </h2>
            <div className="grid gap-3 sm:grid-cols-2">
              {TEMPLATES.map(({ label, prompt: text, icon: Icon }) => (
                <button
                  key={label}
                  type="button"
                  onClick={() => setPrompt(text)}
                  className="card flex items-start gap-3 p-4 text-left hover:border-accent/60"
                >
                  <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-lg bg-accent/15 text-accent-ink">
                    <Icon className="size-4.5" />
                  </span>
                  <span>
                    <span className="block text-sm font-medium text-ink">{label}</span>
                    <span className="mt-0.5 block text-xs text-muted">{text}</span>
                  </span>
                </button>
              ))}
            </div>
          </section>
        </form>

        <aside className="card h-fit">
          <h2 className="px-5 pt-4 pb-2 text-sm font-semibold text-ink">Recent tasks</h2>
          {tasks.isPending && <div className="px-5 pb-5"><Loading /></div>}
          {tasks.isError && <p className="px-5 pb-5 text-sm text-rose-300">{tasks.error.message}</p>}
          {tasks.data?.length === 0 && <p className="px-5 pb-5 text-sm text-muted">No tasks yet.</p>}
          <TaskList tasks={tasks.data ?? []} />
        </aside>
      </div>
    </div>
  )
}
