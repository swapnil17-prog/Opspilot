import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { formatUsd } from '../api/observability'
import { useCheckpoints, useReplay } from '../api/replay'
import type { ModelOverrides, Run, RunBrief, Task } from '../api/types'
import { ModelPicker } from './ModelPicker'
import { StatusBadge } from './StatusBadge'

const models = (r: RunBrief) => Object.values(r.model_overrides ?? {}).join(', ')

/** The task's original run and its replays, plus the form that starts a new replay. */
export function ReplayPanel({ task, run, finished }: { task: Task; run: Run; finished: boolean }) {
  const [open, setOpen] = useState(false)
  const [checkpoint, setCheckpoint] = useState('')
  // Until the picker is touched, show and keep the models this run was given.
  const own = task.runs.find((r) => r.id === run.id)?.model_overrides
  const [overrides, setOverrides] = useState<ModelOverrides | null>(null)
  const points = useCheckpoints(run.id, open)
  const replay = useReplay(run.id, task.id)
  const navigate = useNavigate()

  const start = () =>
    replay.mutate(
      { checkpoint_id: checkpoint || null, model_overrides: overrides },
      { onSuccess: (r) => navigate(`/tasks/${task.id}?run=${r.id}`) },
    )

  return (
    <section aria-label="Runs of this task" className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-slate-900">
          {task.runs.length > 1 ? `Runs of this task (${task.runs.length})` : 'Try it with another model'}
        </h2>
        <button
          type="button"
          onClick={() => setOpen(!open)}
          disabled={!finished}
          aria-expanded={open}
          title={finished ? undefined : 'Available when the run has finished'}
          className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          ↻ Replay {run.replay_from ? 'this replay' : 'this run'}
        </button>
      </div>

      {task.runs.length > 1 && (
        <ul className="mt-3 divide-y divide-slate-100 text-xs">
          {task.runs.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
              <Link
                to={`/tasks/${task.id}?run=${r.id}`}
                aria-current={r.id === run.id ? 'true' : undefined}
                className={r.id === run.id ? 'font-semibold text-slate-900' : 'text-indigo-600 hover:underline'}
              >
                {r.replay_from ? `Replay: ${r.replay_from.label.toLowerCase()}` : 'Original run'}
              </Link>
              <StatusBadge status={r.status} />
              <span className="text-slate-500 tabular-nums">{formatUsd(r.cost_usd)}</span>
              {models(r) && <span className="font-mono text-[11px] text-slate-500">{models(r)}</span>}
              {r.id !== run.id && (
                <Link
                  to={`/runs/${run.id}/compare/${r.id}`}
                  className="ml-auto text-indigo-600 hover:underline"
                >
                  Compare with the shown run →
                </Link>
              )}
            </li>
          ))}
        </ul>
      )}

      {open && (
        <div className="mt-3 space-y-3 border-t border-slate-100 pt-3">
          {points.isPending && <p className="text-xs text-slate-500">Loading checkpoints…</p>}
          {points.isError && <p className="text-xs text-rose-600">{points.error.message}</p>}
          {points.data && (
            <>
              <label className="block text-xs text-slate-500">
                Start from
                <select
                  value={checkpoint}
                  onChange={(e) => setCheckpoint(e.target.value)}
                  className="mt-1 block w-full max-w-md rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-800 outline-none focus:border-indigo-500"
                >
                  {points.data.map((p) => (
                    <option key={p.checkpoint_id ?? 'start'} value={p.checkpoint_id ?? ''}>
                      {p.label}: {p.title}
                    </option>
                  ))}
                </select>
              </label>
              <ModelPicker value={overrides ?? own ?? {}} onChange={setOverrides} />
              <p className="text-xs text-slate-500">
                Everything before that point is reused. The original run stays as it is, nothing is
                added to memory, and an email step asks for your approval again.
              </p>
              {replay.isError && <p className="text-xs text-rose-600">{replay.error.message}</p>}
              <button
                type="button"
                onClick={start}
                disabled={replay.isPending}
                className="rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {replay.isPending ? 'Starting…' : 'Start replay'}
              </button>
            </>
          )}
        </div>
      )}
    </section>
  )
}
