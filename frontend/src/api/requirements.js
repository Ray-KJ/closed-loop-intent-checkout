import { isoTime } from '../lib/authorization'
import { categories } from '../mocks/products'
import { colorSet } from '../lib/colors'

export function parseRequirements(message, draft) {
  const hard = { ...draft.hard }
  const category = /\b(joggers?|trousers?|pants)\b/i.test(message) ? 'Trousers'
    : /\b(t-shirts?|tee|tees)\b/i.test(message) ? 'T-shirt' : /\bdress(?:es)?\b/i.test(message) ? 'Dress' : null
  if (category) hard.category = category
  const colors = []
  if (/\b(navy|dark blue|dark colou?rs?)\b/i.test(message)) colors.push('Dark Blue')
  if (/\b(black|dark colou?rs?)\b/i.test(message)) colors.push('Black')
  if (/\bwhite\b/i.test(message)) colors.push('White')
  if (colors.length) hard.color = colorSet(colors)
  const size = message.match(/\bsize\s+(XS|XL|S|M|L)\b/i)
  if (size) hard.size = size[1].toUpperCase()
  const budget = message.match(/(?:under|budget|up to|max)\s*(?:SGD|\$)?\s*(\d+(?:\.\d{1,2})?)/i)
  if (budget) hard.max_price = Math.round(Number(budget[1]) * 100)
  const features = ['cotton', 'linen', 'relaxed fit', 'slim fit'].filter((text) => message.toLowerCase().includes(text))
  let soft = category ? [] : draft.soft.map((item) => item.text)
  for (const text of features) {
    const alternatives = text.includes('fit') ? ['relaxed fit', 'slim fit'] : ['cotton', 'linen']
    soft = [...soft.filter((item) => !alternatives.includes(item)), text]
  }
  // Preserve text we cannot parse as an explicit unresolved requirement.
  const residue = message.toLowerCase()
    .replace(/(?:under|budget|up to|max)\s*(?:sgd|\$)?\s*\d+(?:\.\d{1,2})?/g, '')
    .replace(/\bsize\s+(?:xs|xl|s|m|l)\b/g, '')
    .replace(/\b(?:joggers?|trousers?|pants|t-shirts?|tees?|dresses|dress|navy|dark blue|dark colou?rs?|black|white|cotton|linen|relaxed fit|slim fit)\b/g, '')
    .replace(/\b(?:i|want|would|like|buy|a|an|the|please|some|in|with|and|or|for|me)\b/g, '')
    .replace(/[\s,.!;:—-]/g, '')
  const unknown = Boolean(residue) || /\b(?:not|no|except|avoid)\b/i.test(message)
  if (unknown || (!category && !colors.length && !size && !budget && !features.length)) soft.push(message.trim())
  return { raw_request: message.trim(), hard, soft: [...new Set(soft)].map((text, index) => ({ id: `s${index + 1}`, text })) }
}
export function validateRequirements({ hard, soft, raw_request, mode, seller_allowlist, unit_max_price }, { allowIncomplete = false } = {}) {
  if (!allowIncomplete && !raw_request?.trim()) throw new Error('Describe what you want to buy.')
  if (!hard || ![null, ...categories].includes(hard.category)) throw new Error('Choose a valid clothing category.')
  if (hard.qty !== null && (!Number.isSafeInteger(hard.qty) || hard.qty < 1 || hard.qty > 99)) throw new Error('Quantity must be a whole number between 1 and 99.')
  if (!allowIncomplete && hard.qty === null) throw new Error('Choose a quantity before creating an authorization.')
  if (hard.max_price !== null && (!Number.isSafeInteger(hard.max_price) || hard.max_price <= 0)) throw new Error('Enter a positive total budget in integer cents.')
  if (unit_max_price != null && (!Number.isSafeInteger(unit_max_price) || unit_max_price <= 0)) throw new Error('Enter a positive per-item price cap in integer cents.')
  if (hard.color !== null && (!Array.isArray(hard.color) || (!allowIncomplete && !hard.color.length) || hard.color.some((value) => typeof value !== 'string' || !value.trim()))) throw new Error('Choose at least one valid color, or allow any color.')
  if (hard.size !== null && !['XS', 'S', 'M', 'L', 'XL'].includes(hard.size)) throw new Error('Choose size XS, S, M, L or XL.')
  if (!['autonomous', 'confirm'].includes(mode)) throw new Error('Choose a valid buying mode.')
  if (seller_allowlist !== null && (!Array.isArray(seller_allowlist) || !seller_allowlist.length || new Set(seller_allowlist).size !== seller_allowlist.length || seller_allowlist.some((value) => typeof value !== 'string' || !value.trim() || value !== value.trim()))) throw new Error('Choose one or more valid stores, or allow any store.')
  if (!Array.isArray(soft) || soft.some((item) => !item.id || !item.text?.trim()) || new Set(soft.map((item) => item.id)).size !== soft.length) throw new Error('Each soft requirement must have a unique ID and text.')
}
export function checkIntent(mandate, product, variant, cart_hash) {
  const { hard } = mandate
  const checks = [
    ['category', product.category, hard.category], ['color', variant.color, colorSet(hard.color)], ['size', variant.size, hard.size],
    ['max_price', variant.price * (hard.qty ?? 1), hard.max_price], ['qty', variant.stock, hard.qty],
  ].map(([field, actual, expected]) => ({ constraint: `hard.${field}`, result: expected === null || (field === 'max_price' ? actual <= expected : field === 'qty' ? actual >= expected : field === 'color' ? expected.includes(actual) : actual === expected) ? 'pass' : 'fail', actor: 'rule_engine', evidence: { field: field === 'max_price' ? 'cart.total' : field === 'qty' ? 'variant.stock' : field === 'category' ? 'product.category' : `variant.${field}`, value: actual } }))
  if (mandate.seller_allowlist !== null) checks.push({ constraint: 'seller_allowlist', result: mandate.seller_allowlist.includes(product.seller_id) ? 'pass' : 'fail', actor: 'rule_engine', evidence: { field: 'product.seller_id', value: product.seller_id } })
  if (mandate.unit_max_price != null) checks.push({ constraint: 'unit_max_price', result: variant.price <= mandate.unit_max_price ? 'pass' : 'fail', actor: 'rule_engine', evidence: { field: 'variant.price', value: variant.price } })
  const text = product.detail_desc
  for (const soft of mandate.soft) {
    const requirement = soft.text.toLowerCase()
    let result = 'exception'
    let quote = ''
    if (requirement === 'cotton' && /cotton blend/i.test(text)) quote = text.match(/cotton blend/i)[0]
    else if (['cotton', 'linen', 'relaxed fit', 'slim fit'].includes(requirement)) {
      const match = text.match(new RegExp(requirement, 'i'))
      const opposite = requirement === 'cotton' ? /linen/i : requirement === 'linen' ? /cotton/i : requirement === 'relaxed fit' ? /slim fit/i : /relaxed fit/i
      if (match) { result = 'pass'; quote = match[0] }
      else if (opposite.test(text)) { result = 'fail'; quote = text.match(opposite)[0] }
    }
    // This deterministic fixture judge is not an LLM; unsupported claims remain exceptions.
    if (!quote || !text.includes(quote)) result = 'exception'
    checks.push({ constraint: `soft.${soft.id}`, result, actor: 'llm_judge', evidence: { quote, source_field: 'detail_desc' }, model: 'fixture-judge-v1' })
  }
  return { intent_id: mandate.intent_id, cart_hash, overall: checks.some((check) => check.result === 'fail') ? 'fail' : checks.some((check) => check.result === 'exception') ? 'exception' : 'pass', constraints: checks, checked_at: isoTime() }
}

export function updatedRequest(previous, message) {
  const text = message.trim()
  return previous?.trim() && previous.trim() !== text ? `${previous.trim()}\nUpdate: ${text}` : text
}
