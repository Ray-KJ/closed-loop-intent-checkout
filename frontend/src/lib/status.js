export const AUTHORIZATION_STATUS = Object.freeze({
  DRAFT: 'DRAFT', REGISTERED: 'REGISTERED', APPROVED: 'APPROVED', FULFILLING: 'FULFILLING',
  COMPLETED: 'COMPLETED', COMPLETED_WITH_EXCEPTIONS: 'COMPLETED_WITH_EXCEPTIONS',
  FAILED: 'FAILED', REVOKED: 'REVOKED', EXPIRED: 'EXPIRED',
})
export const AGENT_MODE = Object.freeze({ AUTO: 'autonomous', CONFIRM: 'confirm' })
export const TERMINAL_STATES = ['COMPLETED', 'COMPLETED_WITH_EXCEPTIONS', 'FAILED', 'REVOKED', 'EXPIRED']
export const statusLabels = {
  DRAFT: 'Draft', REGISTERED: 'Ready to sign', APPROVED: 'Approved', FULFILLING: 'In progress',
  COMPLETED: 'Completed', COMPLETED_WITH_EXCEPTIONS: 'Completed with exceptions', FAILED: 'Failed',
  REVOKED: 'Revoked', EXPIRED: 'Expired', NOT_HELD: 'Not held', HELD: 'In escrow', RELEASED: 'Released to seller', REFUNDED: 'Refunded to wallet',
  WATCHING: 'Watching for price drops', pass: 'Pass', fail: 'Does not match', exception: 'Cannot tell',
}
export const statusTones = {
  DRAFT: 'neutral', REGISTERED: 'info', APPROVED: 'success', FULFILLING: 'info', COMPLETED: 'success',
  COMPLETED_WITH_EXCEPTIONS: 'warning', FAILED: 'danger', REVOKED: 'neutral', EXPIRED: 'neutral',
  WATCHING: 'info', NOT_HELD: 'neutral', HELD: 'info', RELEASED: 'success', REFUNDED: 'neutral', pass: 'success', fail: 'danger', exception: 'warning',
}
export const modeLabel = (mode) => mode === AGENT_MODE.AUTO ? 'Buy automatically' : 'Confirm before paying'
