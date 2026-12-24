import { Check, Copy, Download } from 'lucide-react'
import { useState } from 'react'

const BTN =
  'flex items-center gap-1.5 rounded-lg border border-line-strong px-2.5 py-1.5 text-xs font-medium text-ink-2 hover:bg-raised hover:text-ink'

/** Copy the result, or save it as a Markdown file. */
export function ResultActions({ markdown, name }: { markdown: string; name: string }) {
  const [copied, setCopied] = useState<'yes' | 'failed' | null>(null)

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(markdown)
      setCopied('yes')
    } catch {
      setCopied('failed') // the browser blocked clipboard access
    }
    setTimeout(() => setCopied(null), 2000)
  }

  const download = () => {
    const url = URL.createObjectURL(new Blob([markdown], { type: 'text/markdown' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `${name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'result'}.md`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="mb-5 flex justify-end gap-2">
      <button type="button" onClick={() => void copy()} className={BTN}>
        {copied === 'yes' ? <Check className="size-3.5" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
        <span aria-live="polite">{copied === 'yes' ? 'Copied' : copied === 'failed' ? 'Copy blocked' : 'Copy'}</span>
      </button>
      <button type="button" onClick={download} className={BTN}>
        <Download className="size-3.5" aria-hidden /> Download .md
      </button>
    </div>
  )
}
