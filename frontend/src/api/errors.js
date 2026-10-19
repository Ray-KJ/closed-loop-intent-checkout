const messages = {
  unknown_user: 'Choose a known demo user.', not_found: 'This resource was not found.',
  unbounded: 'Set a spending limit before confirming the brief.',
  expires_too_soon: 'Choose an expiry at least one hour from now.', expires_too_late: 'Choose an expiry within 30 days.',
  expired: 'This authorization has expired. Refresh to see its status.',
  not_draft: 'Only a draft can be edited.', not_allowed: 'This action is unavailable at the current stage.', terminal_state: 'This authorization has already finished.',
  run_in_progress: 'The agent is already running. Wait for its result or refresh.',
  verdict_fail: 'This cart does not meet your requirements and cannot be approved.',
  no_cart: 'Run the agent before approving a cart.', cart_changed: 'Price, stock or cart contents changed. Refresh and run the agent again.',
  insufficient_funds: 'Your wallet has insufficient funds. Add funds and try again.',
  idempotency_key_reused: 'This request key was already used for a different action.',
  already_enrolled: 'A passkey is already registered for this user. Refresh Settings.', credential_exists: 'This passkey has already been registered.',
  challenge_expired: 'The passkey setup expired. Start setup again.', verification_failed: 'Passkey verification failed. Try signing again.',
  uv_required: 'Verify with your device PIN or biometrics to continue.', wrong_user: 'Use a passkey belonging to the selected demo user.', sign_count_regressed: 'The passkey could not be verified. Try another available passkey.',
  already_shipped: 'This order has already shipped.', not_shipped: 'Mark the order shipped before recording delivery.', not_held: 'This escrow has already been settled.',
  llm_unavailable: 'The language-model service is unavailable. Try again later.', stripe_unavailable: 'Stripe is unavailable. Try again later.',
}
function fieldName(field) {
  return String(field || 'request').replace(/^body\./, '').replace(/\.(\d+)(?=\.|$)/g, '[$1]')
}
function valueText(value) {
  const text = typeof value === 'string' ? value : JSON.stringify(value)
  return text?.slice(0, 160) ?? 'the supplied value'
}
export function refusalMessage(detail, status) {
  if (Array.isArray(detail)) return detail.map((issue) => `${fieldName(issue.loc?.filter((part) => part !== 'body' && part !== 'query').join('.'))}: ${issue.msg}`).join(' ')
  if (Array.isArray(detail?.reasons)) return detail.reasons.map((reason) => {
    if (reason === 'unknown_value') return `${fieldName(detail.field)} does not accept ${Object.hasOwn(detail, 'value') ? valueText(detail.value) : 'this value'}.${detail.allowed?.length ? ` Choose: ${detail.allowed.join(', ')}.` : ''}`
    if (reason === 'parse_invalid') return `The parsed request has an invalid ${fieldName(detail.field)}${Object.hasOwn(detail, 'value') ? ` (${valueText(detail.value)})` : ''}. Edit your brief and try again.`
    return messages[reason] || `Request refused: ${reason.replaceAll('_', ' ')}.`
  }).join(' ')
  if (status === 404) return 'Resource or API route not found.'
  if (typeof detail === 'string') return detail
  return `Core could not complete the request (${status}).`
}
