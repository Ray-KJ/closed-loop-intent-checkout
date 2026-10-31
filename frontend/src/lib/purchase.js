import { refusalMessage } from '../api/errors'
import { TERMINAL_STATES } from './status'

export const canRevokeAuthorization = (mandate) => Boolean(mandate?.can_revoke && !mandate.expired && !TERMINAL_STATES.includes(mandate.status))

export const awaitingRunSnapshot = (mandate, intentId, request) => Boolean(request && request.intent_id === intentId && (mandate?.latest_run?.run_id || null) === request.previousRunId)
export const runInProgress = (mandate) => mandate?.latest_run?.state === 'running'
export const hasRetainedCart = (mandate) => Boolean(mandate && !mandate.expired && !mandate.order_id && mandate.status === 'APPROVED' && mandate.mode === 'confirm' &&
  mandate.latest_run?.state === 'completed' && mandate.latest_run.outcome === 'no_match' && mandate.latest_cart && ['pass', 'exception'].includes(mandate.verdict?.overall))
export const shouldFollow = (mandate) => Boolean(mandate && !mandate.expired && mandate.status === 'APPROVED' && (mandate.watching || runInProgress(mandate)))
export function canApproveCart(mandate, coreMode = false) {
  return Boolean(mandate && !mandate.expired && mandate.status === 'APPROVED' && mandate.mode === 'confirm' && mandate.latest_cart &&
    ['pass', 'exception'].includes(mandate.verdict?.overall) && !runInProgress(mandate) && (!coreMode || mandate.cart_approval_options))
}
export function runMessage(mandate) {
  const run = mandate.latest_run
  if (!run) return ''
  if (run.state === 'running') return run.trigger === 'price_drop' ? 'A price dropped. Your agent is searching and checking again.' : 'Your agent is searching and checking this purchase.'
  if (run.state === 'failed') return refusalMessage({ reasons: [run.reason || 'internal_error'] }, 503)
  switch (run.outcome) {
    case 'checked_out': return 'The checked purchase is in progress. Wallet funds are in escrow.'
    case 'awaiting_approval': return mandate.verdict?.overall === 'fail' ? 'The proposed cart failed a requirement and cannot be approved. Run the agent again or revoke this authorization.' : 'Review the proposed cart and evidence before approving. No funds have moved.'
    case 'blocked': return mandate.watching ? 'The last cart failed or could not be verified. Watching for a price drop; your purchase will be checked again.' : 'The intent check blocked this cart. No funds have moved.'
    case 'no_match': return hasRetainedCart(mandate) ? 'The latest search found no new purchase. The cart below is from an earlier run and is still available for review. No funds have moved.' : mandate.watching ? 'No matching purchase yet. Watching for a price drop until this authorization expires.' : 'The agent found no matching purchase. No funds have moved.'
    case 'checkout_failed': return refusalMessage({ reasons: [run.reason || 'cart_changed'] }, 409)
    case 'stopped': return run.reason === 'expired' ? 'This authorization expired before purchase.' : 'This authorization was revoked.'
    default: return ''
  }
}
export function constraintName(mandate, name) {
  const slot = mandate.slots?.[0]?.id || mandate.slot_id || 'slot1'
  return name.startsWith(`${slot}.`) ? name.slice(slot.length + 1) : name
}
