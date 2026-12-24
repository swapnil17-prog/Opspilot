import { lazy, Suspense } from 'react'
import { Link, NavLink, Route, Routes } from 'react-router'
import { NewTaskPage } from './pages/NewTaskPage'
import { useApprovals } from './api/approvals'
// Trace and Usage pull in Recharts; load them on demand to keep the first page light.
const TracePage = lazy(() => import('./pages/TracePage').then((m) => ({ default: m.TracePage })))
const TaskPage = lazy(() => import('./pages/TaskPage').then((m) => ({ default: m.TaskPage })))
const ApprovalsPage = lazy(() => import('./pages/ApprovalsPage').then((m) => ({ default: m.ApprovalsPage })))
const SettingsPage = lazy(() => import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })))
const MemoryPage = lazy(() => import('./pages/MemoryPage').then((m) => ({ default: m.MemoryPage })))
const EvalsPage = lazy(() => import('./pages/EvalsPage').then((m) => ({ default: m.EvalsPage })))
const ComparePage = lazy(() => import('./pages/ComparePage').then((m) => ({ default: m.ComparePage })))
const UsagePage = lazy(() => import('./pages/UsagePage').then((m) => ({ default: m.UsagePage })))

function ApprovalsLink() {
  const pending = useApprovals('pending')
  const n = pending.data?.length ?? 0
  return (
    <NavLink to="/approvals" className={navClass}>
      Approvals
      {n > 0 && (
        <span className="ml-1.5 rounded-full bg-violet-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">
          {n}
          <span className="sr-only"> waiting</span>
        </span>
      )}
    </NavLink>
  )
}

const navClass = ({ isActive }: { isActive: boolean }) =>
  `rounded-md px-3 py-1.5 text-sm ${isActive ? 'bg-slate-100 font-medium text-slate-900' : 'text-slate-600 hover:text-slate-900'}`

export default function App() {
  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-6 px-4">
          <Link to="/" className="flex items-center gap-2 font-semibold text-slate-900">
            <img src="/favicon.svg" alt="" className="size-6" />
            OpsPilot
          </Link>
          <nav className="flex gap-1">
            <NavLink to="/" end className={navClass}>
              New task
            </NavLink>
            <ApprovalsLink />
            <NavLink to="/usage" className={navClass}>
              Usage
            </NavLink>
            <NavLink to="/evals" className={navClass}>
              Evals
            </NavLink>
            <NavLink to="/memory" className={navClass}>
              Memory
            </NavLink>
            <NavLink to="/settings" className={navClass}>
              Settings
            </NavLink>
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-4 py-8">
        <Suspense fallback={<p className="text-sm text-slate-500">Loading…</p>}>
        <Routes>
          <Route path="/" element={<NewTaskPage />} />
          <Route path="/tasks/:taskId" element={<TaskPage />} />
          <Route path="/runs/:runId/trace" element={<TracePage />} />
          <Route path="/runs/:runId/compare/:otherId" element={<ComparePage />} />
          <Route path="/evals" element={<EvalsPage />} />
          <Route path="/usage" element={<UsagePage />} />
          <Route path="/approvals" element={<ApprovalsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/memory" element={<MemoryPage />} />
          <Route path="*" element={<p className="text-sm text-slate-500">Page not found.</p>} />
        </Routes>
        </Suspense>
      </main>
    </div>
  )
}
