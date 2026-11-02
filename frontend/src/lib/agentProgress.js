const text = (value) => typeof value === 'string' ? value : JSON.stringify(value ?? '')
const fields = { q: 'search text', category: 'category', color: 'color', size: 'size', max_price: 'unit price limit' }

// Presentation only: leave stored reasoning and every structured amount untouched.
// Unlabelled numbers, IDs, fractions and ranges are not inferred as SGD cents.
export function reasoningForDisplay(value) {
  return text(value).replace(/(?<![\p{L}\p{N}_.,+−-])(?:SGD\s*)?(\d{1,3}(?:,\d{3})+|\d+)(?:\s*[-‐‑–]\s*|\s+)(?:SGD\s+)?cents?\b/giu, (original, digits, offset, source) => {
    const prefix = source.slice(0, offset)
    if (/(?:\b[A-Z]{3}|US\$|\p{Sc})\s*$/u.test(prefix) || /\b(?:usd|eur|gbp|aud|cad|myr)\s*$/i.test(prefix)) return original
    // Do not convert just the last endpoint of a shared-unit range or alternative.
    if (/\d[\d,.]*\s*(?:to|and|or|[-–—−/])\s*$/i.test(prefix)) return original
    const cents = digits.replaceAll(',', '')
    if (!Number.isSafeInteger(Number(cents))) return original
    const exact = BigInt(cents)
    return `SGD ${exact / 100n}.${String(exact % 100n).padStart(2, '0')}`
  })
}

function slotLabel(slot, mandate) {
  const index = mandate.slots?.findIndex((item) => item.id === slot) ?? -1
  const entry = index >= 0 ? mandate.slots[index] : null
  if (entry) return `Item ${index + 1}${entry.hard?.category ? ` (${entry.hard.category})` : ''}`
  if (slot === (mandate.slot_id || 'slot1')) return `Item 1${mandate.hard?.category ? ` (${mandate.hard.category})` : ''}`
  return slot ? `Item reference “${text(slot)}”` : 'The selection'
}

export function rejectionMessage(reason, proposal = {}, mandate = {}) {
  const indexed = Number.isInteger(reason?.item) && reason.item >= 0
  const item = indexed && Array.isArray(proposal.items) ? proposal.items[reason.item] : null
  const label = indexed ? `Item ${reason.item + 1}` : slotLabel(reason?.slot, mandate)
  switch (reason?.code) {
    case 'unknown_variant': return `${label}: the proposed variant was not found in the catalogue${item?.variant_id ? ` (${text(item.variant_id)})` : ''}.`
    case 'unknown_slot': return `${label}: the selection does not match a product in this authorization${item?.slot ? ` (${text(item.slot)})` : ''}.`
    case 'duplicate_slot': return `${label}: more than one variant was proposed. Choose one variant for this item.`
    case 'unfilled_slot': return `${label}: no variant was selected.`
    case 'qty_mismatch': {
      const expected = mandate.slots?.find((slot) => slot.id === item?.slot)?.hard?.qty ?? (item?.slot === (mandate.slot_id || 'slot1') ? mandate.hard?.qty : null)
      return `${label}: ${item?.qty != null ? `quantity ${text(item.qty)} was proposed` : 'the proposed quantity does not match'}${expected != null ? `; the authorization requires ${expected}` : ' the authorization'}.`
    }
    case 'mixed_sellers': {
      const names = Array.isArray(reason.sellers) ? reason.sellers.map((id) => mandate.seller_details?.find((seller) => seller.seller_id === id)?.name || text(id)).join(', ') : ''
      return `The proposed items come from different stores${names ? ` (${names})` : ''}. All items must be from one store.`
    }
    case 'invalid_filters': return reason.field === 'filters' || !reason.field ? 'The search filters are missing or invalid.' : fields[reason.field] ? `The ${fields[reason.field]} filter is invalid.` : `Unsupported search filter: “${text(reason.field)}”.`
    case 'invalid_pick': return indexed ? `${label}: the selection must include a product variant and a whole-number quantity.` : 'The proposed cart must contain a list of product selections.'
    case 'unknown_kind': return `The proposed action${proposal.kind != null ? ` “${text(proposal.kind)}”` : ''} is not supported. It was not executed.`
    default: return `Core rejected this proposal${reason?.code ? ` (${text(reason.code)})` : ''}.`
  }
}
