import { useMemo, useState, type MouseEvent } from 'react'
import { formatMs, formatTokens, formatUsd } from '../api/observability'
import type { Span, SpanKind, RoutedModel } from '../api/types'
import { agentHex, agentLabel } from './labels'

interface Node {
  span: Span
  depth: number
  children: Node[]
  cost: number // own cost for LLM spans, subtree total otherwise
  tokens: number
}

const KIND_LABEL: Record<SpanKind, string> = { run: 'run', step: 'step', llm: 'LLM', tool: 'tool' }
const STRIPES = 'repeating-linear-gradient(135deg, rgba(255,255,255,.55) 0 2px, transparent 2px 5px)'

/** Builds the span tree from parent ids and rolls LLM cost/tokens up to every ancestor. */
export function buildTree(spans: Span[]): Node[] {
  const nodes = new Map<string, Node>()
  for (const span of spans) nodes.set(span.span_id, { span, depth: 0, children: [], cost: 0, tokens: 0 })
  const roots: Node[] = []
  for (const node of nodes.values()) {
    const parent = node.span.parent_id ? nodes.get(node.span.parent_id) : undefined
    if (parent) parent.children.push(node)
    else roots.push(node)
  }
  const visit = (node: Node, depth: number) => {
    node.depth = depth
    node.children.sort((a, b) => a.span.start_offset_ms - b.span.start_offset_ms)
    node.cost = node.span.kind === 'llm' ? node.span.cost_usd : 0
    node.tokens = node.span.kind === 'llm' ? node.span.total_tokens : 0
    for (const child of node.children) {
      visit(child, depth + 1)
      node.cost += child.cost
      node.tokens += child.tokens
    }
  }
  roots.sort((a, b) => a.span.start_offset_ms - b.span.start_offset_ms)
  roots.forEach((r) => visit(r, 0))
  return roots
}

function barStyle(span: Span, total: number) {
  const left = (span.start_offset_ms / total) * 100
  // A span still running extends to the end of the timeline.
  const end = span.latency_ms == null ? total : span.start_offset_ms + span.latency_ms
  const width = Math.max(((end - span.start_offset_ms) / total) * 100, 0.4)
  const color = agentHex(span.agent)
  const container = span.kind === 'run' || span.kind === 'step'
  return {
    left: `${left}%`,
    width: `${Math.min(width, 100 - left)}%`,
    background: container ? `${color}55` : color,
    backgroundImage: span.kind === 'tool' ? STRIPES : undefined,
    boxShadow: span.status === 'error' ? '0 0 0 2px #dc3c3d' : undefined,
  }
}

interface Tip {
  span: Span
  node: Node
  x: number
  y: number
}

/** Which model handled a span: its own for an LLM call; for a step, every model used inside it. */
function ModelCell({ span, routed }: { span: Span; routed?: RoutedModel }) {
  const models = span.models ?? (span.model ? [span.model] : [])
  if (models.length === 0) return <span className="text-slate-300">—</span>
  const own = span.kind === 'llm'
  const fellBack = span.kind === 'step' && routed?.fallback && models.includes(routed.model)
  const title = fellBack
    ? `Fallback: ${routed!.skipped.join('; ')}`
    : routed?.overridden && span.kind === 'step'
      ? 'Chosen for this run (override)'
      : models.join(', ')
  return (
    <span className="flex min-w-0 items-center gap-1" title={title}>
      <span className={`truncate font-mono text-[11px] ${own ? 'text-slate-800' : 'text-slate-500'}`}>
        {models.join(', ')}
      </span>
      {fellBack && (
        <span className="shrink-0 rounded bg-orange-50 px-1 text-[10px] text-orange-800">fallback</span>
      )}
    </span>
  )
}

export function TraceWaterfall({
  spans,
  selected,
  onSelect,
  routed,
}: {
  spans: Span[]
  selected: string | null
  onSelect: (id: string) => void
  routed?: Record<string, RoutedModel>
}) {
  const roots = useMemo(() => buildTree(spans), [spans])
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const [tip, setTip] = useState<Tip | null>(null)

  const total = Math.max(
    1,
    ...spans.map((s) => s.start_offset_ms + (s.latency_ms ?? 0)),
  )
  const rows: Node[] = []
  const walk = (n: Node) => {
    rows.push(n)
    if (!collapsed.has(n.span.span_id)) n.children.forEach(walk)
  }
  roots.forEach(walk)

  const toggle = (id: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  const ticks = [0, 0.25, 0.5, 0.75, 1]
  const showTip = (e: MouseEvent, node: Node) =>
    setTip({ span: node.span, node, x: e.clientX, y: e.clientY })

  return (
    <div className="relative text-xs" onMouseLeave={() => setTip(null)}>
      <div className="grid grid-cols-[minmax(13rem,1.3fr)_minmax(8rem,0.9fr)_minmax(10rem,2fr)_4.5rem_5.5rem_4.5rem] items-end gap-x-3 border-b border-slate-200 pb-1.5 font-medium text-slate-500">
        <span>Span</span>
        <span>Model</span>
        <div className="relative h-4">
          {ticks.map((t) => (
            <span
              key={t}
              className="absolute top-0 text-[10px] font-normal whitespace-nowrap text-slate-400 tabular-nums"
              style={{ left: `${t * 100}%`, transform: `translateX(-${t * 100}%)` }}
            >
              {t === 0 ? '0' : formatMs(t * total)}
            </span>
          ))}
        </div>
        <span className="text-right">Tokens</span>
        <span className="text-right">Cost</span>
        <span className="text-right">Latency</span>
      </div>

      <ul role="tree" aria-label="Trace spans">
        {rows.map((node) => {
          const s = node.span
          const open = !collapsed.has(s.span_id)
          const own = s.kind === 'llm'
          return (
            <li
              key={s.span_id}
              role="treeitem"
              aria-level={node.depth + 1}
              aria-expanded={node.children.length ? open : undefined}
              aria-selected={selected === s.span_id}
              onClick={() => onSelect(s.span_id)}
              className={`grid cursor-pointer grid-cols-[minmax(13rem,1.3fr)_minmax(8rem,0.9fr)_minmax(10rem,2fr)_4.5rem_5.5rem_4.5rem] items-center gap-x-3 border-b border-slate-50 py-1 ${
                selected === s.span_id ? 'bg-indigo-50' : 'hover:bg-slate-50'
              }`}
            >
              <div className="flex min-w-0 items-center gap-1" style={{ paddingLeft: node.depth * 14 }}>
                {node.children.length ? (
                  <button
                    type="button"
                    aria-label={open ? `Collapse ${s.name}` : `Expand ${s.name}`}
                    onClick={(e) => {
                      e.stopPropagation()
                      toggle(s.span_id)
                    }}
                    className="w-4 shrink-0 text-slate-400 hover:text-slate-700"
                  >
                    {open ? '▾' : '▸'}
                  </button>
                ) : (
                  <span className="w-4 shrink-0" />
                )}
                <span
                  className="size-2 shrink-0 rounded-full"
                  style={{ background: agentHex(s.agent) }}
                  aria-hidden
                />
                <span className="truncate font-medium text-slate-800" title={s.name}>
                  {s.name}
                </span>
                <span className="shrink-0 rounded bg-slate-100 px-1 text-[10px] text-slate-500">
                  {KIND_LABEL[s.kind]}
                </span>
                {s.status === 'error' && (
                  <span className="shrink-0 font-medium text-rose-700">⚠ error</span>
                )}
                {s.status === 'running' && <span className="shrink-0 text-amber-700">running</span>}
              </div>
              <ModelCell span={s} routed={routed?.[s.agent]} />
              <div
                className="relative h-5"
                onMouseMove={(e) => showTip(e, node)}
                onMouseLeave={() => setTip(null)}
              >
                <div className="absolute inset-y-0 left-0 right-0 border-l border-slate-100" />
                <div className="absolute top-1/2 h-2.5 -translate-y-1/2 rounded-[3px]" style={barStyle(s, total)} />
              </div>
              <span className={`text-right tabular-nums ${own ? 'text-slate-800' : 'text-slate-400'}`}>
                {node.tokens ? formatTokens(node.tokens) : '—'}
              </span>
              <span className={`text-right tabular-nums ${own ? 'font-medium text-slate-900' : 'text-slate-400'}`}>
                {node.cost ? formatUsd(node.cost) : '—'}
              </span>
              <span className="text-right text-slate-600 tabular-nums">{formatMs(s.latency_ms)}</span>
            </li>
          )
        })}
      </ul>

      {tip && (
        <div
          role="tooltip"
          className="pointer-events-none fixed z-20 w-64 rounded-md border border-slate-200 bg-white p-2.5 text-xs shadow-lg"
          style={{ left: Math.min(tip.x + 14, window.innerWidth - 272), top: tip.y + 14 }}
        >
          <p className="font-medium text-slate-900">{tip.span.name}</p>
          <p className="mb-1.5 flex items-center gap-1.5 text-slate-500">
            <span className="size-2 rounded-full" style={{ background: agentHex(tip.span.agent) }} />
            {agentLabel(tip.span.agent)} · {KIND_LABEL[tip.span.kind]}
            {tip.span.model ? ` · ${tip.span.model}` : ''}
          </p>
          <dl className="grid grid-cols-2 gap-y-0.5 tabular-nums">
            <dt className="text-slate-500">Starts at</dt>
            <dd className="text-right text-slate-800">{formatMs(tip.span.start_offset_ms)}</dd>
            <dt className="text-slate-500">Duration</dt>
            <dd className="text-right text-slate-800">{formatMs(tip.span.latency_ms)}</dd>
            {tip.node.tokens > 0 && (
              <>
                <dt className="text-slate-500">Tokens{tip.span.kind === 'llm' ? '' : ' (total)'}</dt>
                <dd className="text-right text-slate-800">
                  {tip.span.kind === 'llm'
                    ? `${formatTokens(tip.span.prompt_tokens)} in / ${formatTokens(tip.span.completion_tokens)} out`
                    : formatTokens(tip.node.tokens)}
                </dd>
                <dt className="text-slate-500">Cost{tip.span.kind === 'llm' ? '' : ' (total)'}</dt>
                <dd className="text-right font-medium text-slate-900">{formatUsd(tip.node.cost)}</dd>
              </>
            )}
          </dl>
          {tip.span.error && <p className="mt-1.5 break-words text-rose-700">{tip.span.error}</p>}
        </div>
      )}
    </div>
  )
}

export function WaterfallLegend({ agents }: { agents: string[] }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-slate-600">
      {agents.map((a) => (
        <span key={a} className="flex items-center gap-1.5">
          <span className="size-2.5 rounded-full" style={{ background: agentHex(a) }} aria-hidden />
          {agentLabel(a)}
        </span>
      ))}
      <span className="mx-1 h-3 w-px bg-slate-200" aria-hidden />
      <span className="flex items-center gap-1.5">
        <span className="h-2.5 w-5 rounded-[3px]" style={{ background: '#257de055' }} aria-hidden />
        step
      </span>
      <span className="flex items-center gap-1.5">
        <span className="h-2.5 w-5 rounded-[3px]" style={{ background: '#257de0' }} aria-hidden />
        LLM call
      </span>
      <span className="flex items-center gap-1.5">
        <span
          className="h-2.5 w-5 rounded-[3px]"
          style={{ background: '#257de0', backgroundImage: STRIPES }}
          aria-hidden
        />
        tool call
      </span>
      <span className="text-slate-400">Grey numbers are totals of the spans nested inside.</span>
    </div>
  )
}
