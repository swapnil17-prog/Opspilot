import { useApprovals } from '../api/approvals'
import { Loading } from '../components/Loading'
import { PageHeader } from '../components/PageHeader'
import { ApprovalCard } from '../components/ApprovalCard'

/** Approvals inbox: actions the agents want to take that need a human decision. */
export function ApprovalsPage() {
  const pending = useApprovals('pending')
  const decided = useApprovals('decided')

  return (
    <div className="space-y-8">
      <PageHeader title="Approvals" description="Agents pause here before anything leaves OpsPilot. Approve, edit or reject; the run then carries on from where it stopped." />

      <section aria-labelledby="pending-h" className="space-y-3">
        <h2 id="pending-h" className="text-sm font-semibold text-ink">
          Waiting for you {pending.data ? `(${pending.data.length})` : ''}
        </h2>
        {pending.isPending && <Loading />}
        {pending.isError && <p className="text-sm text-rose-300">{pending.error.message}</p>}
        {pending.data?.length === 0 && (
          <p className="rounded-lg border border-dashed border-line-strong bg-surface p-6 text-center text-sm text-muted">
            Nothing to approve. Ask for a follow-up email in a task (e.g. “…and send a follow-up
            email to their team”) to see one here.
          </p>
        )}
        {pending.data?.map((a) => <ApprovalCard key={a.id} approval={a} />)}
      </section>

      {decided.data && decided.data.length > 0 && (
        <section aria-labelledby="decided-h" className="space-y-3">
          <h2 id="decided-h" className="text-sm font-semibold text-ink">
            Recently decided
          </h2>
          {decided.data.slice(0, 10).map((a) => (
            <ApprovalCard key={a.id} approval={a} />
          ))}
        </section>
      )}
    </div>
  )
}
