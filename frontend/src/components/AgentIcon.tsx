import { Bot, BrainCircuit, FileSearch, Gavel, Inbox, PenLine, Search, Send, ShieldCheck, Workflow, type LucideIcon } from 'lucide-react'
import { AGENT_COLORS } from './labels'

const ICONS: Record<string, LucideIcon> = {
  planner: Workflow,
  supervisor: Workflow,
  researcher: Search,
  inbox_analyst: Inbox,
  doc_analyst: FileSearch,
  writer: PenLine,
  critic: ShieldCheck,
  emailer: Send,
  memory: BrainCircuit,
  judge: Gavel,
}

/** An agent's icon on a tile in its own color. Always shown next to the agent's name. */
export function AgentIcon({ agent, size = 'md' }: { agent: string; size?: 'sm' | 'md' }) {
  const Icon = ICONS[agent] ?? Bot
  const color = AGENT_COLORS[agent === 'planner' ? 'supervisor' : agent] ?? 'bg-raised text-ink-2'
  return (
    <span
      aria-hidden
      className={`grid shrink-0 place-items-center rounded-lg ${size === 'sm' ? 'size-7' : 'size-9'} ${color}`}
    >
      <Icon className={size === 'sm' ? 'size-3.5' : 'size-4.5'} />
    </span>
  )
}
