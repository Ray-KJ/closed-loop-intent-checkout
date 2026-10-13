import { Link } from 'react-router'
import { Icon } from './Icon'

export function Button({ variant = 'primary', to, children, className = '', ...props }) {
  const classes = `button button-${variant} ${className}`
  return to ? <Link to={to} className={classes} {...props}>{children}</Link>
    : <button type="button" className={classes} {...props}>{children}</button>
}

export function Card({ children, className = '', ...props }) {
  return <section className={`card ${className}`} {...props}>{children}</section>
}

export function PageIntro({ eyebrow, title, children, action }) {
  return <div className="page-intro"><div>
    {eyebrow && <p className="eyebrow">{eyebrow}</p>}<h1>{title}</h1>
    {children && <p className="page-description">{children}</p>}
  </div>{action}</div>
}

export function EmptyState({ title, children, action }) {
  return <div className="empty-state"><span className="empty-icon"><Icon name="box" size={26} /></span>
    <h2>{title}</h2><p>{children}</p>{action}
  </div>
}
