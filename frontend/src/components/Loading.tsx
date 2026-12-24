/** Placeholder shown while a page or list loads. */
export function Loading() {
  return (
    <div role="status" className="space-y-3">
      <span className="sr-only">Loading…</span>
      {['w-1/3', 'w-full', 'w-2/3'].map((w) => (
        <div key={w} aria-hidden className={`h-4 animate-pulse rounded-md bg-raised ${w}`} />
      ))}
    </div>
  )
}
