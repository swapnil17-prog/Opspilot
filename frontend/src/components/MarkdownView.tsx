import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

export function MarkdownView({ children }: { children: string }) {
  return (
    <article className="prose prose-invert max-w-[75ch] text-ink-2 prose-headings:font-semibold prose-headings:tracking-tight prose-headings:text-ink prose-h1:text-2xl prose-h2:mt-8 prose-h2:border-b prose-h2:border-line prose-h2:pb-2 prose-h2:text-lg prose-h3:text-base prose-a:text-accent-ink prose-strong:text-ink prose-li:marker:text-accent prose-hr:border-line prose-th:text-ink prose-tr:border-line">
      <Markdown remarkPlugins={[remarkGfm]}>{children}</Markdown>
    </article>
  )
}
