import { useEffect } from 'react'
import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from 'react-router'
import { AppHeader } from './components/AppHeader'
import NotFoundPage from './pages/NotFoundPage'
import LoginPage from './pages/LoginPage'
import SettingsPage from './pages/SettingsPage'
import CataloguePage from './pages/CataloguePage'
import AgentPage from './pages/AgentPage'
import ApprovalPage from './pages/ApprovalPage'
import AuthorizationsPage from './pages/AuthorizationsPage'
import WalletPage from './pages/WalletPage'
import OrdersPage from './pages/OrdersPage'
import OrderDetailPage from './pages/OrderDetailPage'
import { UserProvider } from './state/UserProvider'
import { useUser } from './state/useUser'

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
    <Route path="wallet" element={<WalletPage />} />
    <Route path="orders" element={<OrdersPage />} />
    <Route path="orders/:orderId" element={<OrderDetailPage />} />
    <Route path="approve/:authorizationId" element={<ApprovalPage />} />
    <Route path="authorizations" element={<AuthorizationsPage />} />
    <Route path="agent" element={<AgentPage />} />
    <Route path="catalogue" element={<CataloguePage />} />
    <Route path="login" element={<LoginPage />} />
    <Route path="settings" element={<SettingsPage />} />
    <Route path="*" element={<NotFoundPage />} />
  </Route></Routes></UserProvider></BrowserRouter>
}
