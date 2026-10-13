import { NavLink, Link } from 'react-router'
import { Icon } from './Icon'

export function Brand() {
  return <Link to="/catalogue" className="brand" aria-label="Relay home"><span className="brand-mark"><Icon name="arrow" size={22} /></span>relay<span className="brand-period">.</span></Link>
}
export function AppHeader({ user = null }) {
  return <header className="app-header"><div className="header-inner">
    <Brand />
    <nav aria-label="Main navigation">
      <NavLink to="/catalogue">Catalogue</NavLink><NavLink to="/agent">Buy with agent</NavLink>
      <NavLink to="/wallet">Wallet</NavLink><NavLink to="/orders">Orders</NavLink><NavLink to="/authorizations">Authorizations</NavLink>
    </nav>
    <div className="header-account">
      <NavLink to="/settings" className="settings-link" aria-label="Settings"><Icon name="settings" /><span>Settings</span></NavLink>
      {user ? <span className="user-email" title={user.email}><span className="avatar">{user.email[0].toUpperCase()}</span><span>{user.email}</span></span>
        : <Link to="/login" className="button button-outline">Sign in</Link>}
    </div>
  </div></header>
}
