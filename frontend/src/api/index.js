import { request, newId } from './store'

function requireUser(state) {
  if (!state.user) throw new Error('Sign in to your demo account first.')
  return state.user
}
export const getUser = () => request((state) => state.user)
export function signIn({ email, password, confirmPassword }, creating = false) {
  return request((state) => {
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) throw new Error('Enter a valid email address.')
    if (password.length < 8) throw new Error('Use at least 8 characters for your password.')
    if (creating && password !== confirmPassword) throw new Error('Passwords do not match.')
    let user = state.accounts.find((account) => account.email === email)
    if (creating && user) throw new Error('This demo account already exists. Sign in instead.')
    if (!user) {
      user = { user_id: newId('usr'), email, hasPasskey: false }
      state.accounts.push(user)
      seedDemoWallet(state, user.user_id)
    }
    state.user = user
    return user // Demo identity only; no password is stored and no real session is created.
  })
}
export const signOut = () => request((state) => { state.user = null; return null })
export const createPasskey = () => request((state) => {
  const user = requireUser(state)
  user.hasPasskey = true
  state.accounts.find((account) => account.user_id === user.user_id).hasPasskey = true
  return user
})
export const getSellers = () => request((state) => ({ sellers: state.sellers }))

/** Initial demo funds only; purchase and escrow transfers arrive with the wallet flow. */
function seedDemoWallet(state, userId) {
  const ref = newId('txn')
  const at = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z')
  state.transfers.push({ transfer_id: ref, kind: 'seed', order_id: null,
    idempotency_key: `seed:${userId}`, from: 'seed', to: `wallet:${userId}`, amount: 20000 })
  state.ledger.push(
    { entry_id: newId('ent'), account: 'seed', amount: -20000, ref, at },
    { entry_id: newId('ent'), account: `wallet:${userId}`, amount: 20000, ref, at },
  )
}
