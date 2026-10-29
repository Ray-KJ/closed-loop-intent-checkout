import { constraintName } from '../lib/purchase'
import { colorLabel } from '../lib/colors'
import { money } from '../lib/format'
import { allowedStoreNames, sellerName } from '../lib/sellers'
import { StatusPill } from './ui'

const labels = { category: 'Category', color: 'Color', size: 'Size', qty: 'Quantity' }
const hasValue = (value) => value !== undefined && value !== null

function keyFor(mandate, constraint = '') {
  const key = constraintName(mandate || {}, constraint)
  const marker = ['.hard.', '.soft.'].find((part) => key.includes(part))
  return marker ? key.slice(key.indexOf(marker) + 1) : key
}

function requirementLabel(check, mandate) {
  const key = keyFor(mandate, check.constraint)
  if (key === 'max_total') return hasValue(mandate?.hard?.max_price) ? `Total ≤ ${money(mandate.hard.max_price)}` : 'Total budget'
  if (key === 'unit_max_price' || (key === 'hard.max_price' && (!mandate || mandate.slots))) {
    const cap = mandate?.unit_max_price ?? mandate?.slots?.[0]?.hard?.max_price
    return hasValue(cap) ? `Unit price ≤ ${money(cap)}` : 'Unit price limit'
  }
  if (key === 'seller_allowlist') return mandate ? `Allowed stores: ${allowedStoreNames(mandate.seller_allowlist ?? null, mandate.seller_details)}` : 'Allowed stores'
  if (key.startsWith('soft.')) return mandate?.soft?.find((item) => item.id === key.slice(5))?.text || `Text requirement (${key.slice(5)})`
  const field = key.startsWith('hard.') ? key.slice(5) : key
  if (field === 'max_price') return hasValue(mandate?.hard?.max_price) ? `Total ≤ ${money(mandate.hard.max_price)}` : 'Total budget'
  const label = labels[field]
  if (!label) return check.constraint || 'Recorded requirement'
  if (!mandate?.hard || !Object.hasOwn(mandate.hard, field)) return label
  const value = mandate.hard[field]
  return `${label}: ${value === null ? 'Any' : field === 'color' ? colorLabel(value) : value}`
}

function actualValue(check, mandate) {
  const value = check.evidence?.value
  if (!hasValue(value)) return 'No value recorded'
  const key = keyFor(mandate, check.constraint)
  if (['hard.max_price', 'unit_max_price', 'max_total'].includes(key)) return Number.isSafeInteger(value) ? money(value) : 'No amount recorded'
  if (key === 'hard.qty') return `${value} available in stock`
  if (key === 'seller_allowlist') return sellerName(value, mandate?.seller_details)
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

export function VerdictRows({ verdict, mandate, simulated = false }) {
  const checks = Array.isArray(verdict?.constraints) ? verdict.constraints : []
  if (!checks.length) return <p className="small muted mt">No individual check results were recorded.</p>
  return <div className="verdict-list mt">{checks.map((check, index) => {
    const soft = check.actor === 'llm_judge' || keyFor(mandate, check.constraint).startsWith('soft.')
    return <div key={`${check.constraint}-${index}`} className="verdict-row">
      <div><strong>{requirementLabel(check, mandate)}</strong><span className="small muted">{soft ? `Text requirement · ${simulated ? 'Simulated judge' : 'LLM judge'}` : 'Structured requirement · Rule check'}</span></div>
      <StatusPill status={check.result} />
      <p className="small">{soft ? check.evidence?.quote ? <>Evidence: “{check.evidence.quote}” {check.evidence.source_field && <span className="muted">from {check.evidence.source_field}</span>}</> : 'No quote available. This requirement could not be verified.' : <>Actual: {actualValue(check, mandate)}</>}</p>
      {soft && <p className="small muted evidence-model">{check.model ? `Model: ${check.model}` : simulated ? 'Simulated result' : 'No model response recorded'}</p>}
    </div>
  })}</div>
}
