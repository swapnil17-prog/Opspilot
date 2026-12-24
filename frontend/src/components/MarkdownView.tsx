import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

export function MarkdownView({ children }: { children: string }) {
  return (
    <article className="prose prose-slate max-w-none prose-headings:tracking-tight prose-a:text-indigo-600">
      <Markdown remarkPlugins={[remarkGfm]}>{children}</Markdown>
    </article>
  )
}
