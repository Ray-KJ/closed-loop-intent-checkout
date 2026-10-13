import { useEffect } from 'react'
import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from 'react-router'
import { AppHeader } from './components/AppHeader'
import WorkspacePage from './pages/WorkspacePage'
import NotFoundPage from './pages/NotFoundPage'
import LoginPage from './pages/LoginPage'
import SettingsPage from './pages/SettingsPage'
import CataloguePage from './pages/CataloguePage'
import AgentPage from './pages/AgentPage'
import { UserProvider } from './state/UserProvider'
import { useUser } from './state/useUser'

const workspaces = [
  { path: 'wallet', eyebrow: 'YOUR MONEY, ACCOUNTED FOR', title: 'Your wallet', description: 'Available funds, held purchases and a record of every movement.', emptyTitle: 'Wallet overview', emptyText: 'Your balance and transaction history will appear here.' },
  { path: 'orders', eyebrow: 'FROM CHECKOUT TO DELIVERY', title: 'Your orders', description: 'Follow your purchases from checkout to delivery.', emptyTitle: 'No orders yet', emptyText: 'Purchased items will appear here.' },
  { path: 'authorizations', eyebrow: 'PERMISSION & CONTROL', title: 'Your authorizations', description: 'Your purchase permissions and their progress in one place.', emptyTitle: 'No authorizations yet', emptyText: 'Your purchase briefs will appear here.' },
]

function Layout() {
  const { pathname } = useLocation()
  const { user } = useUser()
  useEffect(() => { window.scrollTo(0, 0) }, [pathname])
  return <><a href="#main" className="skip-link">Skip to content</a><AppHeader user={user} />
    <main id="main" className="main-content"><Outlet /></main>
    <footer className="app-footer"><span>relay. <span className="muted">/ Your shopping, delegated.</span></span><span className="muted">Sandbox demo · No real payments</span></footer>
  </>
}

export default function App() {
  return <BrowserRouter><UserProvider><Routes><Route element={<Layout />}>
    <Route index element={<Navigate to="/catalogue" replace />} />
    {workspaces.map((workspace) => <Route key={workspace.path} path={workspace.path} element={<WorkspacePage {...workspace} />} />)}
    <Route path="agent" element={<AgentPage />} />
    <Route path="catalogue" element={<CataloguePage />} />
    <Route path="login" element={<LoginPage />} />
    <Route path="settings" element={<SettingsPage />} />
    <Route path="*" element={<NotFoundPage />} />
  </Route></Routes></UserProvider></BrowserRouter>
}
