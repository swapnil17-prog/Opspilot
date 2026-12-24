import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { useDecideApproval } from '../api/approvals'
import type { Approval, EmailArgs } from '../api/types'
import { agentLabel } from './labels'

const DECIDED: Record<Approval['status'], { label: string; cls: string }> = {
  pending: { label: 'Waiting for you', cls: 'bg-violet-50 text-violet-800 ring-violet-200' },
  approved: { label: 'Approved', cls: 'bg-emerald-50 text-emerald-800 ring-emerald-200' },
  edited: { label: 'Approved with edits', cls: 'bg-emerald-50 text-emerald-800 ring-emerald-200' },
  rejected: { label: 'Rejected', cls: 'bg-slate-100 text-slate-700 ring-slate-200' },
}

function EmailPreview({ args }: { args: EmailArgs }) {
  return (
    <dl className="grid grid-cols-[4.5rem_1fr] gap-x-3 gap-y-1.5 text-sm">
      <dt className="text-slate-500">To</dt>
      <dd className="break-all text-slate-900">
        {args.to.length ? args.to.join(', ') : <span className="text-orange-800">No recipient yet: edit to add one</span>}
      </dd>
      <dt className="text-slate-500">Subject</dt>
      <dd className="font-medium text-slate-900">{args.subject}</dd>
      <dt className="sr-only">Body</dt>
      <dd className="col-span-2 mt-1 rounded-md border border-slate-200 bg-slate-50 p-3 text-[13px] leading-relaxed whitespace-pre-wrap text-slate-800">
        {args.body}
      </dd>
    </dl>
  )
}

/** One approval: preview the tool call, then approve, edit or reject it. */
export function ApprovalCard({ approval, showTask = true }: { approval: Approval; showTask?: boolean }) {
  const decide = useDecideApproval()
  const [mode, setMode] = useState<'view' | 'edit' | 'reject'>('view')
  const proposed = approval.proposed_args
  const [to, setTo] = useState(proposed.to.join(', '))
  const [subject, setSubject] = useState(proposed.subject)
  const [body, setBody] = useState(proposed.body)
  const [comment, setComment] = useState('')
  const pending = approval.status === 'pending'
  const shown = approval.final_args ?? proposed
  const senderReady = approval.context?.sender_ready !== false
  const badge = DECIDED[approval.status]

  const submitEdit = (e: FormEvent) => {
    e.preventDefault()
    decide.mutate({
      action: 'edit',
      id: approval.id,
      comment: comment || undefined,
      args: { to: to.split(/[,\s;]+/).filter(Boolean), subject, body },
    })
  }

  return (
    <article className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm" aria-label={approval.title}>
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="font-medium text-slate-900">{approval.title}</h3>
          <p className="text-xs text-slate-500">
            {agentLabel(approval.agent ?? 'emailer')} wants to run <code className="text-[11px]">{approval.tool}</code>
            {showTask && (
              <>
                {' · '}
                <Link to={`/tasks/${approval.task_id}?run=${approval.run_id}`} className="text-indigo-600 hover:underline">
                  {approval.company ?? 'Untitled task'}
                </Link>
              </>
            )}
            {' · '}
            {new Date(approval.created_at).toLocaleString()}
          </p>
        </div>
        <span className={`rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${badge.cls}`}>
          {badge.label}
        </span>
      </header>

      {pending && !senderReady && (
        <p role="status" className="mt-3 rounded-md bg-orange-50 p-2.5 text-xs text-orange-900">
          ⚠ Gmail sending isn't enabled, so approving will not send anything.{' '}
          <Link to="/settings" className="font-medium underline">
            Enable sending
          </Link>{' '}
          first, or reject this email.
        </p>
      )}

      <div className="mt-3">
        {mode === 'edit' ? (
          <form id={`edit-${approval.id}`} onSubmit={submitEdit} className="space-y-2.5 text-sm">
            <label className="block">
              <span className="text-xs text-slate-500">To (comma-separated)</span>
              <input
                value={to}
                onChange={(e) => setTo(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 outline-none focus:border-indigo-500"
              />
            </label>
            <label className="block">
              <span className="text-xs text-slate-500">Subject</span>
              <input
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 outline-none focus:border-indigo-500"
              />
            </label>
            <label className="block">
              <span className="text-xs text-slate-500">Body</span>
              <textarea
                value={body}
                onChange={(e) => setBody(e.target.value)}
                rows={9}
                className="mt-1 w-full resize-y rounded-md border border-slate-300 px-2.5 py-1.5 font-[inherit] text-[13px] leading-relaxed outline-none focus:border-indigo-500"
              />
            </label>
          </form>
        ) : (
          <EmailPreview args={shown} />
        )}
      </div>

      {!pending && (
        <div className="mt-3 space-y-1 text-xs text-slate-600">
          {approval.comment && <p>Your note: “{approval.comment}”</p>}
          {approval.result?.status === 'sent' && (
            <p className="text-emerald-800">✓ Sent{String(approval.result.message_id ?? '').startsWith('fake-') ? ' to the fake outbox (demo, not delivered)' : ''}</p>
          )}
          {approval.result?.status === 'failed' && (
            <p className="text-rose-700">✕ Not sent: {String(approval.result.error ?? '')}</p>
          )}
          {approval.status === 'rejected' && <p>Nothing was sent.</p>}
        </div>
      )}

      {pending && (
        <footer className="mt-4 space-y-2">
          {mode === 'reject' && (
            <input
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              placeholder="Reason (optional)"
              aria-label="Reason for rejecting"
              className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm outline-none focus:border-indigo-500"
            />
          )}
          <div className="flex flex-wrap items-center gap-2">
            {mode === 'view' && (
              <>
                <button
                  type="button"
                  disabled={decide.isPending || proposed.to.length === 0}
                  title={proposed.to.length === 0 ? 'Add a recipient with Edit first' : undefined}
                  onClick={() => decide.mutate({ action: 'approve', id: approval.id })}
                  className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Approve &amp; send
                </button>
                <button
                  type="button"
                  onClick={() => setMode('edit')}
                  className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-sm text-slate-700 hover:border-indigo-300"
                >
                  Edit
                </button>
                <button
                  type="button"
                  onClick={() => setMode('reject')}
                  className="rounded-lg px-3 py-1.5 text-sm text-slate-600 hover:text-rose-700"
                >
                  Reject
                </button>
              </>
            )}
            {mode === 'edit' && (
              <>
                <button
                  type="submit"
                  form={`edit-${approval.id}`}
                  disabled={decide.isPending}
                  className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  Send edited email
                </button>
                <button type="button" onClick={() => setMode('view')} className="px-3 py-1.5 text-sm text-slate-600">
                  Cancel
                </button>
              </>
            )}
            {mode === 'reject' && (
              <>
                <button
                  type="button"
                  disabled={decide.isPending}
                  onClick={() => decide.mutate({ action: 'reject', id: approval.id, comment: comment || undefined })}
                  className="rounded-lg bg-rose-600 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-rose-500 disabled:opacity-50"
                >
                  Reject: don't send
                </button>
                <button type="button" onClick={() => setMode('view')} className="px-3 py-1.5 text-sm text-slate-600">
                  Cancel
                </button>
              </>
            )}
          </div>
          {decide.isError && (
            <p role="alert" className="text-sm text-rose-600">
              {decide.error.message}
            </p>
          )}
        </footer>
      )}
    </article>
  )
}
