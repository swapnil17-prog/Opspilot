import { BrainCircuit, ChartNoAxesColumn, CircleCheckBig, FlaskConical, LayoutDashboard, Menu, Plus, Settings, SquarePen, X, type LucideIcon } from 'lucide-react'
import { lazy, Suspense, useState, type ReactNode } from 'react'
import { Link, NavLink, Route, Routes, useLocation } from 'react-router'
import { useApprovals } from './api/approvals'
import { useModelRouting } from './api/memory'
import { Loading } from './components/Loading'
import { NewTaskPage } from './pages/NewTaskPage'

// Pages with charts pull in Recharts; load every page but New task on demand.
const OverviewPage = lazy(() => import('./pages/OverviewPage').then((m) => ({ default: m.OverviewPage })))
const TracePage = lazy(() => import('./pages/TracePage').then((m) => ({ default: m.TracePage })))
const TaskPage = lazy(() => import('./pages/TaskPage').then((m) => ({ default: m.TaskPage })))
const ApprovalsPage = lazy(() => import('./pages/ApprovalsPage').then((m) => ({ default: m.ApprovalsPage })))
const SettingsPage = lazy(() => import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })))
const MemoryPage = lazy(() => import('./pages/MemoryPage').then((m) => ({ default: m.MemoryPage })))
const EvalsPage = lazy(() => import('./pages/EvalsPage').then((m) => ({ default: m.EvalsPage })))
const ComparePage = lazy(() => import('./pages/ComparePage').then((m) => ({ default: m.ComparePage })))
const UsagePage = lazy(() => import('./pages/UsagePage').then((m) => ({ default: m.UsagePage })))

const NAV: { group: string; items: { to: string; label: string; icon: LucideIcon }[] }[] = [
  {
    group: 'Workspace',
    items: [
      { to: '/', label: 'Overview', icon: LayoutDashboard },
      { to: '/new', label: 'New task', icon: SquarePen },
      { to: '/approvals', label: 'Approvals', icon: CircleCheckBig },
      { to: '/memory', label: 'Memory', icon: BrainCircuit },
    ],
  },
  {
    group: 'Insights',
    items: [
      { to: '/usage', label: 'Usage', icon: ChartNoAxesColumn },
      { to: '/evals', label: 'Evals', icon: FlaskConical },
    ],
  },
  { group: 'System', items: [{ to: '/settings', label: 'Settings', icon: Settings }] },
]

function Brand() {
  return (
    <Link to="/" className="flex items-center gap-2.5 text-base font-semibold tracking-tight text-ink">
      <img src="/favicon.svg" alt="" className="size-7" />
      <span>
        Ops<span className="brand-text">Pilot</span>
      </span>
    </Link>
  )
}

function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const waiting = useApprovals('pending').data?.length ?? 0
  return (
    <>
      {open && <div aria-hidden onClick={onClose} className="fixed inset-0 z-30 bg-black/60 lg:hidden" />}
      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-60 flex-col border-r border-line bg-side transition-transform duration-200 lg:visible lg:translate-x-0 ${
          open ? 'translate-x-0' : 'invisible -translate-x-full'
        }`}
      >
        <div className="flex h-14 items-center justify-between px-5">
          <Brand />
          <button type="button" onClick={onClose} aria-label="Close menu" className="text-muted hover:text-ink lg:hidden">
            <X className="size-5" />
          </button>
        </div>
        <nav aria-label="Main" className="flex-1 space-y-6 overflow-y-auto px-3 py-4">
          {NAV.map(({ group, items }) => (
            <div key={group}>
              <p className="mb-1.5 px-2.5 text-[11px] font-medium text-faint">{group}</p>
              <ul className="space-y-0.5">
                {items.map(({ to, label, icon: Icon }) => (
                  <li key={to}>
                    <NavLink
                      to={to}
                      end={to === '/'}
                      onClick={onClose}
                      className={({ isActive }) =>
                        `flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm ${
                          isActive
                            ? 'bg-accent/15 font-medium text-ink ring-1 ring-accent/30 ring-inset [&>svg]:text-accent-ink'
                            : 'text-muted hover:bg-raised hover:text-ink'
                        }`
                      }
                    >
                      <Icon className="size-4 shrink-0" aria-hidden />
                      {label}
                      {to === '/approvals' && waiting > 0 && (
                        <span className="ml-auto rounded-full bg-amber-400 px-1.5 text-[11px] font-semibold text-canvas tabular-nums">
                          {waiting}
                          <span className="sr-only"> waiting</span>
                        </span>
                      )}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </nav>
        <ModeNote />
      </aside>
    </>
  )
}

/** Says when the scripted demo models are in use, so nobody mistakes their output for the real thing. */
function ModeNote() {
  const provider = useModelRouting().data?.llm_provider
  if (provider !== 'fake') return null
  return (
    <div className="m-3 rounded-xl border border-line bg-raised p-3 text-xs">
      <p className="font-medium text-ink">Demo mode</p>
      <p className="mt-0.5 text-muted">Scripted models, no API cost. Add keys in .env for real output.</p>
    </div>
  )
}

function sectionName(path: string): string {
  if (path.startsWith('/tasks/')) return 'Run'
  if (path.endsWith('/trace')) return 'Trace'
  if (path.includes('/compare/')) return 'Compare runs'
  return NAV.flatMap((g) => g.items).find((i) => i.to === path)?.label ?? 'Not found'
}

function TopBar({ onMenu }: { onMenu: () => void }) {
  const { pathname } = useLocation()
  return (
    <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-line bg-canvas/85 px-4 backdrop-blur sm:px-6">
      <button type="button" onClick={onMenu} aria-label="Open menu" className="text-muted hover:text-ink lg:hidden">
        <Menu className="size-5" />
      </button>
      <p className="text-sm text-muted">
        <span className="hidden sm:inline">OpsPilot <span aria-hidden className="mx-1.5 text-faint">/</span> </span>
        <span className="font-medium text-ink">{sectionName(pathname)}</span>
      </p>
      {pathname !== '/new' && pathname !== '/' && (
        <Link to="/new" className="ml-auto flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-ink hover:bg-raised text-sm font-medium">
          <Plus className="size-4" aria-hidden /> New task
        </Link>
      )}
    </header>
  )
}

function Shell({ children }: { children: ReactNode }) {
  const [menu, setMenu] = useState(false)
  return (
    <div className="min-h-screen lg:pl-60">
      <Sidebar open={menu} onClose={() => setMenu(false)} />
      <TopBar onMenu={() => setMenu(true)} />
      <main className="mx-auto max-w-7xl px-4 py-7 sm:px-6">{children}</main>
    </div>
  )
}

export default function App() {
  return (
    <Shell>
      <Suspense fallback={<Loading />}>
        <Routes>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/new" element={<NewTaskPage />} />
          <Route path="/tasks/:taskId" element={<TaskPage />} />
          <Route path="/runs/:runId/trace" element={<TracePage />} />
          <Route path="/runs/:runId/compare/:otherId" element={<ComparePage />} />
          <Route path="/evals" element={<EvalsPage />} />
          <Route path="/usage" element={<UsagePage />} />
          <Route path="/approvals" element={<ApprovalsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/memory" element={<MemoryPage />} />
          <Route path="*" element={<p className="text-sm text-muted">Page not found.</p>} />
        </Routes>
      </Suspense>
    </Shell>
  )
}
