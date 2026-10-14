import { useEffect, useId, useRef } from 'react'
import { statusLabels, statusTones } from '../lib/status'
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

export function StatusPill({ status, tone, children }) {
  return <span className={`status-pill tone-${tone || statusTones[status] || 'neutral'}`}>
    <span className="status-dot" />{children || statusLabels[status] || status}
  </span>
}
export function InfoCallout({ children, tone = 'info', title }) {
  return <div className={`info-callout tone-${tone}`} role={tone === 'danger' ? 'alert' : undefined}>
    <Icon name={tone === 'success' ? 'check' : 'shield'} />
    <div>{title && <strong>{title}</strong>}{children}</div>
  </div>
}
export function FormField({ label, hint, error, as: Control = 'input', className = '', id, ...props }) {
  const generatedId = useId()
  const inputId = id || generatedId
  return <div className={`form-field ${className}`}>
    <label htmlFor={inputId}>{label}</label>
    <Control id={inputId} aria-describedby={hint || error ? `${inputId}-hint` : undefined}
      aria-invalid={error ? true : undefined} {...props} />
    {(hint || error) && <small id={`${inputId}-hint`} className={error ? 'error-text' : ''}>{error || hint}</small>}
  </div>
}
export function FilterTabs({ options, value, onChange, label = 'Filter', variant = 'chips' }) {
  return <div className={`filter-tabs ${variant}`} role="group" aria-label={label}>
    {options.map((option) => <button key={option.value} type="button" aria-pressed={value === option.value}
      className={value === option.value ? 'selected' : ''} onClick={() => onChange(option.value)}>
      {option.label}{option.count !== undefined && <span className="tab-count">{option.count}</span>}
    </button>)}
  </div>
}
export function AsyncState({ resource, children, allowEmpty = false }) {
  if (resource.loading && resource.data === null) return <div className="loading-state" role="status">
    <span className="spinner" /> Loading…
  </div>
  if (resource.error) return <Card><InfoCallout tone="danger" title="We couldn’t load this page.">{resource.error}</InfoCallout>
    <Button variant="outline" className="mt" onClick={resource.reload}>Try again</Button>
  </Card>
  if (resource.data === null && !allowEmpty) return <Card><EmptyState title="Nothing here yet">Try again in a moment.</EmptyState></Card>
  return children
}
export function ActionError({ error }) {
  return error ? <InfoCallout tone="danger">{error}</InfoCallout> : null
}

export function Modal({ title, children, onClose }) {
  const dialog = useRef(null)
  const titleId = useId()
  useEffect(() => {
    const element = dialog.current
    element.showModal()
    return () => element.close()
  }, [])
  return <dialog ref={dialog} className="modal" aria-labelledby={titleId}
    onCancel={(event) => { event.preventDefault(); onClose() }}
    onClick={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <div className="modal-inner">
      <div className="card-heading"><h2 id={titleId}>{title}</h2>
        <button className="icon-button" onClick={onClose} aria-label="Close dialog"><Icon name="close" /></button>
      </div>
      {children}
    </div>
  </dialog>
}
export function KeyValueGrid({ entries }) {
  return <dl className="key-value-grid">{entries.map(([label, value]) => <div key={label}>
    <dt>{label}</dt><dd>{value ?? '—'}</dd>
  </div>)}</dl>
}
export function StatusStepper({ order }) {
  const current = order.escrow === 'RELEASED' || order.escrow === 'REFUNDED' ? 4 : order.shipped_at ? 3 : 2
  const steps = ['Purchase approved', 'Funds in escrow', order.escrow === 'REFUNDED' && !order.shipped_at ? 'Revoked before shipment' : 'Shipped', order.escrow === 'REFUNDED' ? 'Funds refunded' : 'Delivery checked']
  return <ol className="status-stepper" aria-label="Order progress">{steps.map((label, index) =>
    <li key={label} className={index < current ? 'done' : index === current ? 'current' : ''} aria-current={index === current ? 'step' : undefined}>
      <span className="step-number">{index < current ? <Icon name="check" size={16} /> : index + 1}</span><span>{label}<small>{index < current ? 'Complete' : index === current ? 'Next step' : 'Pending'}</small></span>
    </li>)}
  </ol>
}