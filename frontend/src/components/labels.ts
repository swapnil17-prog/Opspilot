export const AGENT_LABELS: Record<string, string> = {
  supervisor: 'Supervisor',
  researcher: 'Researcher',
  doc_analyst: 'Doc analyst',
  writer: 'Writer',
  critic: 'Critic',
  inbox_analyst: 'Inbox analyst',
  emailer: 'Emailer',
  memory: 'Memory',
  judge: 'Eval judge',
}

// Chips: tints of the same hue each agent has in charts (AGENT_HEX), so an agent is
// recognisable across the activity feed, trace waterfall and usage dashboard.
export const AGENT_COLORS: Record<string, string> = {
  supervisor: 'bg-blue-50 text-blue-700',
  researcher: 'bg-orange-50 text-orange-700',
  doc_analyst: 'bg-teal-50 text-teal-700',
  writer: 'bg-amber-50 text-amber-800',
  critic: 'bg-pink-50 text-pink-700',
  inbox_analyst: 'bg-green-50 text-green-800',
  emailer: 'bg-violet-50 text-violet-700',
  memory: 'bg-stone-100 text-amber-900',
}

// Categorical chart colors, fixed per agent (never by rank). Validated with the dataviz
// palette checker (all 8 slots): adjacent CVD dE >= 11.8, normal-vision dE >= 20.5 on white. Four slots are
// below 3:1 contrast, so every chart pairs them with text labels or a table.
export const AGENT_HEX: Record<string, string> = {
  supervisor: '#257de0',
  researcher: '#f47230',
  doc_analyst: '#00b894',
  writer: '#f2a600',
  critic: '#ee7fac',
  inbox_analyst: '#008a17',
  emailer: '#6a4ce2',
  memory: '#9c5a1f',
}
export const OTHER_HEX = '#8c8c8c'
export const agentHex = (agent: string) => AGENT_HEX[agent] ?? OTHER_HEX
export const agentLabel = (agent: string) => AGENT_LABELS[agent] ?? agent
