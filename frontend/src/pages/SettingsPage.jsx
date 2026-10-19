import { useSearchParams, useNavigate } from 'react-router'
import { createPasskey, signOut, isCoreMode, prepareAuthorizationSamples } from '../api'
import { useAction } from '../hooks/useResource'
import { useUser } from '../state/useUser'
import { Button, Card, PageIntro, AsyncState, EmptyState, StatusPill, InfoCallout, ActionError } from '../components/ui'
import { Icon } from '../components/Icon'

export default function SettingsPage() {
  const userState = useUser()
  const { user } = userState
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const action = useAction()
  const requestedReturn = params.get('returnTo') || '/agent'
  const returnTo = /^\/agent(?:\?|$)|^\/approve\//.test(requestedReturn) ? requestedReturn : '/agent'
  async function setup() {
    const result = await action.run(createPasskey)
    if (result) userState.setUser(result)
  }
  async function logout() {
    const result = await action.run(signOut)
    if (result === null) { userState.setUser(null); navigate('/login') }
  }
  async function prepareSamples() {
    if (await action.run(prepareAuthorizationSamples)) navigate('/authorizations')
  }
  return <div className="settings-page"><PageIntro eyebrow="MAKE IT YOURS" title="Settings">Your demo identity and signing passkey.</PageIntro>
    <AsyncState resource={{ ...userState, data: user }} allowEmpty>{user ? <div className="stack">
      <InfoCallout tone={user.hasPasskey ? 'success' : 'info'} title={user.hasPasskey ? 'Your signing passkey is ready.' : 'Set up a signing passkey.'}>{user.hasPasskey ? 'You can sign authorizations and approve confirmation-mode carts.' : 'The passkey approves purchases. It is separate from demo account access.'}</InfoCallout><ActionError error={action.error} />
      <Card className="settings-card"><span className="settings-icon avatar">{user.email[0].toUpperCase()}</span><div><h2>Demo identity</h2><p className="account-email">{user.email}</p><p className="small muted">Choose a demo user to access their workspace. Passkeys sign purchases; they are not used for login.</p></div><Button variant="outline" onClick={logout} disabled={action.pending}>Switch user</Button></Card>
      <Card className="settings-card"><span className="settings-icon icon-tile"><Icon name="key" size={24} /></span><div><div className="setting-title"><h2>Signing passkey</h2><StatusPill tone={user.hasPasskey ? 'success' : 'neutral'}>{user.hasPasskey ? 'Ready' : 'Not set up'}</StatusPill></div><p className="muted">Sign your authorization and separately approve a proposed cart.</p><p className="small muted">{isCoreMode ? 'Your browser creates a device passkey; Core verifies and stores the public credential.' : 'Local demo only. No real WebAuthn credential is created.'}</p></div><Button variant={user.hasPasskey ? 'outline' : 'primary'} onClick={setup} disabled={action.pending || user.hasPasskey}>{user.hasPasskey ? 'Passkey created' : 'Create passkey'}</Button></Card>
      <Card className="settings-card"><span className="settings-icon icon-tile"><Icon name="card" size={24} /></span><div><h2>Wallet funding</h2><p className="muted">{isCoreMode ? 'Core manages your wallet balance and escrow.' : 'Each local demo user starts with SGD 200. Purchases use wallet funds and escrow.'}</p><p className="small muted">No per-order card setup is required.</p></div><Button to="/wallet" variant="outline">Open wallet</Button></Card>
      {!isCoreMode && <Card className="settings-card"><span className="settings-icon icon-tile"><Icon name="shield" size={24} /></span><div><h2>Sample authorizations</h2><p className="muted">Five records in your regular authorization list: revoked, expired, failed, completed and one waiting for a price drop.</p><p className="small muted">Existing matching records are reused; older duplicates are archived. New sample purchases use demo wallet funds.</p></div><Button variant="outline" onClick={prepareSamples} disabled={action.pending}>Prepare five samples</Button></Card>}
      {user.hasPasskey && <div className="settings-return"><Button to={returnTo}>{returnTo.startsWith('/approve') ? 'Return to authorization' : 'Back to your agent'}<Icon name="arrow" size={17} /></Button></div>}
    </div> : <Card><EmptyState title="Sign in to set things up" action={<Button to="/login">Sign in</Button>}>Your demo identity and signing passkey will appear here.</EmptyState></Card>}</AsyncState>
  </div>
}
