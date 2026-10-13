import { useEffect } from 'react'
import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from 'react-router'
import { AppHeader } from './components/AppHeader'
import WorkspacePage from './pages/WorkspacePage'
import NotFoundPage from './pages/NotFoundPage'

const workspaces = [
  { path: 'catalogue', eyebrow: 'YOUR SHOPPING, DELEGATED', title: 'Clothes that meet your brief.', description: 'Set the requirements. Inspect the evidence. Keep control of your purchase.', emptyTitle: 'No listings yet', emptyText: 'Clothing listings will appear here.' },
  { path: 'agent', eyebrow: 'BUY WITH AGENT', title: 'A good purchase starts with a clear brief.', description: 'Your request, requirements and purchase permissions belong here.', emptyTitle: 'Your buying workspace', emptyText: 'The purchase brief editor will appear here.' },
  { path: 'wallet', eyebrow: 'YOUR MONEY, ACCOUNTED FOR', title: 'Your wallet', description: 'Available funds, held purchases and a record of every movement.', emptyTitle: 'Wallet overview', emptyText: 'Your balance and transaction history will appear here.' },
  { path: 'orders', eyebrow: 'FROM CHECKOUT TO DELIVERY', title: 'Your orders', description: 'Follow your purchases from checkout to delivery.', emptyTitle: 'No orders yet', emptyText: 'Purchased items will appear here.' },
  { path: 'authorizations', eyebrow: 'PERMISSION & CONTROL', title: 'Your authorizations', description: 'Your purchase permissions and their progress in one place.', emptyTitle: 'No authorizations yet', emptyText: 'Your purchase briefs will appear here.' },
  { path: 'settings', eyebrow: 'MAKE IT YOURS', title: 'Settings', description: 'Your identity and signing passkey.', emptyTitle: 'Account settings', emptyText: 'Account and passkey controls will appear here.' },
  { path: 'login', eyebrow: 'ACCOUNT ACCESS', title: 'Welcome back.', description: 'Pick up where you left off.', emptyTitle: 'Sign in to your workspace', emptyText: 'Account access will appear here.' },
]

function Layout() {
  const { pathname } = useLocation()
  useEffect(() => { window.scrollTo(0, 0) }, [pathname])
  return <><a href="#main" className="skip-link">Skip to content</a><AppHeader />
    <main id="main" className="main-content"><Outlet /></main>
    <footer className="app-footer"><span>relay. <span className="muted">/ Your shopping, delegated.</span></span><span className="muted">Sandbox demo · No real payments</span></footer>
  </>
}

export default function App() {
  return <BrowserRouter><Routes><Route element={<Layout />}>
    <Route index element={<Navigate to="/catalogue" replace />} />
    {workspaces.map((workspace) => <Route key={workspace.path} path={workspace.path} element={<WorkspacePage {...workspace} />} />)}
    <Route path="*" element={<NotFoundPage />} />
  </Route></Routes></BrowserRouter>
}
