import { useState } from 'react'
import { useNavigate } from 'react-router'
import { getDemoUsers, signIn, isCoreMode } from '../api'
import { useAction, useResource } from '../hooks/useResource'
import { useUser } from '../state/useUser'
import { Button, Card, FormField, InfoCallout, ActionError, AsyncState } from '../components/ui'
import { Icon } from '../components/Icon'

export default function LoginPage() {
  const userState = useUser()
  const users = useResource(getDemoUsers)
  const [selectedId, setSelectedId] = useState('')
  const action = useAction()
  const navigate = useNavigate()
  async function submit(event) {
    event.preventDefault()
    const user = await action.run(() => signIn({ user_id: selectedId || users.data?.[0]?.user_id }))
    if (user) { userState.setUser(user); navigate('/catalogue') }
  }
  return <div className="login-layout">
    <section className="login-story"><p className="eyebrow">A LITTLE LESS TO DO</p><h1>Shopping that<br />works on <span>your terms.</span></h1>
      <p>Give your agent a clear brief. Keep control of your budget. Make room for the rest of your day.</p>
      <div className="login-points"><p><Icon name="shield" />You set the spending limits.</p><p><Icon name="key" />You approve the authorization.</p><p><Icon name="box" />Your delivery is checked before the seller is paid.</p></div>
    </section>
    <Card className="login-card"><h2>Choose your demo identity.</h2><p className="muted">Return to your purchases or explore with another demo user.</p>
      <AsyncState resource={users}><form className="stack" onSubmit={submit}>
        <FormField label="Demo user" as="select" required value={selectedId || users.data?.[0]?.user_id || ''} onChange={(event) => setSelectedId(event.target.value)}>{users.data?.map((user) => <option key={user.user_id} value={user.user_id}>{user.name || user.email} · {user.email}</option>)}</FormField>
        <InfoCallout>This selects a demo identity. Your signing passkey separately approves purchase permissions and carts.</InfoCallout>
        <ActionError error={action.error || userState.error} />
        <Button type="submit" disabled={action.pending || !users.data?.length}>{action.pending ? 'Please wait…' : 'Continue with this user'}<Icon name="arrow" size={17} /></Button>
      </form></AsyncState>
      <p className="login-footnote">{isCoreMode ? 'Using the seeded users configured for Core.' : 'Local demo identities and funds are stored on this browser.'}</p>
      {userState.user && <Button variant="outline" to="/catalogue">Continue as {userState.user.email}</Button>}
    </Card>
  </div>
}
