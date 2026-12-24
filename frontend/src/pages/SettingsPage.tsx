import { useSearchParams } from 'react-router'
import { useConnectGoogle, useDisconnectGoogle, useGoogleStatus } from '../api/approvals'
import type { GoogleGrant } from '../api/types'

function Grant({
  title,
  description,
  scope,
  grant,
  connectLabel,
  onConnect,
  onDisconnect,
  disabled,
  busy,
}: {
  title: string
  description: string
  scope: string
  grant: GoogleGrant
  connectLabel: string
  onConnect: () => void
  onDisconnect: () => void
  disabled: boolean
  busy: boolean
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-4 py-4">
      <div className="min-w-0 max-w-xl">
        <p className="flex items-center gap-2 font-medium text-slate-900">
          {title}
          {grant.connected ? (
            <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-800 ring-1 ring-emerald-200 ring-inset">
              ✓ Connected{grant.account_email ? ` · ${grant.account_email}` : ''}
            </span>
          ) : (
            <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">Not connected</span>
          )}
        </p>
        <p className="mt-1 text-sm text-slate-500">{description}</p>
        <p className="mt-1 text-xs text-slate-400">
          Scope: <code>{scope}</code>
        </p>
      </div>
      {grant.connected ? (
        <button
          type="button"
          disabled={disabled || busy}
          onClick={onDisconnect}
          className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700 hover:border-rose-300 hover:text-rose-700 disabled:opacity-50"
        >
          Disconnect
        </button>
      ) : (
        <button
          type="button"
          disabled={disabled || busy}
          onClick={onConnect}
          className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
        >
          {connectLabel}
        </button>
      )}
    </div>
  )
}

/** Integrations: connect Gmail read-only, and separately allow sending. */
export function SettingsPage() {
  const [params] = useSearchParams()
  const status = useGoogleStatus()
  const connect = useConnectGoogle()
  const disconnect = useDisconnectGoogle()
  const connected = params.get('gmail_connected')
  const oauthError = params.get('gmail_error')
  const s = status.data
  const locked = !s || s.provider !== 'google' || !s.configured

  return (
    <div className="max-w-3xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Settings</h1>
        <p className="mt-1 text-sm text-slate-500">Connections the agents can use.</p>
      </div>

      {connected && (
        <p role="status" className="rounded-md bg-emerald-50 p-3 text-sm text-emerald-900">
          ✓ Gmail {connected === 'gmail_send' ? 'sending' : 'read-only access'} connected.
        </p>
      )}
      {oauthError && (
        <p role="alert" className="rounded-md bg-rose-50 p-3 text-sm text-rose-800">
          Couldn't connect Gmail: {oauthError}
        </p>
      )}

      <section className="rounded-lg border border-slate-200 bg-white px-5">
        <h2 className="border-b border-slate-100 py-3 text-sm font-semibold text-slate-900">Gmail</h2>
        {status.isPending && <p className="py-4 text-sm text-slate-500">Loading…</p>}
        {status.isError && <p className="py-4 text-sm text-rose-600">{status.error.message}</p>}
        {s?.provider === 'fake' && (
          <p className="mt-3 rounded-md bg-blue-50 p-3 text-xs text-blue-900">
            Demo mode (<code>GMAIL_PROVIDER=fake</code>): a canned inbox and an outbox that never
            delivers. Set <code>GMAIL_PROVIDER=google</code> to use a real account.
          </p>
        )}
        {s?.provider === 'disabled' && (
          <p className="mt-3 rounded-md bg-slate-50 p-3 text-xs text-slate-700">
            Gmail is turned off (<code>GMAIL_PROVIDER=disabled</code>).
          </p>
        )}
        {s?.provider === 'google' && !s.configured && (
          <p className="mt-3 rounded-md bg-orange-50 p-3 text-xs text-orange-900">
            Set <code>GOOGLE_OAUTH_CLIENT_ID</code>, <code>GOOGLE_OAUTH_CLIENT_SECRET</code> and{' '}
            <code>TOKEN_ENCRYPTION_KEY</code> in <code>.env</code> to connect Gmail.
          </p>
        )}
        {s && (
          <div className="divide-y divide-slate-100">
            <Grant
              title="Read your inbox"
              description="The Inbox analyst searches threads that mention the company and pulls out action items and contacts. It can read, never send, change or delete."
              scope="gmail.readonly"
              grant={s.read}
              connectLabel="Connect Gmail (read-only)"
              onConnect={() => connect.mutate('gmail_read')}
              onDisconnect={() => disconnect.mutate('gmail_read')}
              disabled={locked}
              busy={connect.isPending || disconnect.isPending}
            />
            <Grant
              title="Send emails you approve"
              description="A separate permission, used only by the send_email tool, and only after you approve each email in Approvals."
              scope="gmail.send"
              grant={s.send}
              connectLabel="Enable sending"
              onConnect={() => connect.mutate('gmail_send')}
              onDisconnect={() => disconnect.mutate('gmail_send')}
              disabled={locked}
              busy={connect.isPending || disconnect.isPending}
            />
          </div>
        )}
        {(connect.isError || disconnect.isError) && (
          <p role="alert" className="pb-4 text-sm text-rose-600">
            {(connect.error ?? disconnect.error)?.message}
          </p>
        )}
      </section>
    </div>
  )
}
