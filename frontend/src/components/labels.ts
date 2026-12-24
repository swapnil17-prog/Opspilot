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
  supervisor: 'bg-blue-400/10 text-blue-300',
  researcher: 'bg-orange-400/10 text-orange-300',
  doc_analyst: 'bg-teal-400/10 text-teal-300',
  writer: 'bg-amber-400/10 text-amber-300',
  critic: 'bg-pink-400/10 text-pink-300',
  inbox_analyst: 'bg-green-400/10 text-green-300',
  emailer: 'bg-violet-400/10 text-violet-300',
  memory: 'bg-stone-400/10 text-amber-300',
}

// Categorical chart colors, fixed per agent (never by rank). Validated with the dataviz
// palette checker on the dark card surface (#111629): adjacent CVD dE >= 10.3, normal-vision
// dE >= 18.8, every slot >= 3:1 contrast. Charts still pair colors with text labels.
export const AGENT_HEX: Record<string, string> = {
  supervisor: '#338ced',
  researcher: '#e76624',
  doc_analyst: '#00a380',
  writer: '#c98a00',
  critic: '#d86a98',
  inbox_analyst: '#0c9b22',
  emailer: '#7d62ee',
  memory: '#b0703a',
}
export const OTHER_HEX = '#7c86a6'
export const agentHex = (agent: string) => AGENT_HEX[agent] ?? OTHER_HEX
export const agentLabel = (agent: string) => AGENT_LABELS[agent] ?? agent
