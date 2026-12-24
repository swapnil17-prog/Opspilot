import type { EmailOutcome } from '../api/types'

/** What happened to the follow-up email after the human decision. */
export function EmailOutcomeView({ email }: { email: EmailOutcome }) {
  const styles = {
    sent: 'bg-emerald-400/10 text-emerald-300',
    rejected: 'bg-raised text-ink-2',
    failed: 'bg-rose-400/10 text-rose-300',
  }[email.status]
  const fake = email.message_id?.startsWith('fake-')
  return (
    <div role="status" className={`mb-5 rounded-md p-3 text-sm ${styles}`}>
      <p className="font-medium">
        {email.status === 'sent' &&
          `✓ Follow-up email sent to ${email.to.join(', ')}${email.action === 'edit' ? ' (with your edits)' : ''}`}
        {email.status === 'rejected' && '– You rejected the follow-up email; nothing was sent'}
        {email.status === 'failed' && `✕ The follow-up email was not sent: ${email.error ?? 'unknown error'}`}
      </p>
      {fake && email.status === 'sent' && (
        <p className="mt-0.5 text-xs">Demo mode: it went to the fake outbox and was not delivered.</p>
      )}
      {email.comment && <p className="mt-0.5 text-xs">Your note: “{email.comment}”</p>}
      {email.status !== 'rejected' && (
        <details className="mt-1.5 text-xs">
          <summary className="cursor-pointer">Show email</summary>
          <p className="mt-1.5 font-medium">{email.subject}</p>
          <p className="mt-1 whitespace-pre-wrap">{email.body}</p>
        </details>
      )}
    </div>
  )
}
