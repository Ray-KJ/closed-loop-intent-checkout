import { useState } from 'react'
import { useNavigate } from 'react-router'
import { signIn } from '../api'
import { useAction } from '../hooks/useResource'
import { useUser } from '../state/useUser'
import { Button, Card, FormField, FilterTabs, InfoCallout, ActionError, AsyncState } from '../components/ui'
import { Icon } from '../components/Icon'

export default function LoginPage() {
  const userState = useUser()
  const [tab, setTab] = useState('signin')
  const [fields, setFields] = useState({ email: '', password: '', confirmPassword: '' })
  const action = useAction()
  const navigate = useNavigate()
  const creating = tab === 'create'
  const change = (key) => (event) => setFields({ ...fields, [key]: event.target.value })
  async function submit(event) {
    event.preventDefault()
    const user = await action.run(() => signIn(fields, creating))
    if (user) { userState.setUser(user); navigate('/catalogue') }
  }
  return <div className="login-layout">
    <section className="login-story"><p className="eyebrow">A LITTLE LESS TO DO</p><h1>Shopping that<br />works on <span>your terms.</span></h1>
      <p>Give your agent a clear brief. Keep control of your budget. Make room for the rest of your day.</p>
      <div className="login-points"><p><Icon name="shield" />You set the spending limits.</p><p><Icon name="key" />You approve the authorization.</p><p><Icon name="box" />Your delivery is checked before the seller is paid.</p></div>
    </section>
    <Card className="login-card"><AsyncState resource={{ ...userState, data: userState.user }} allowEmpty>
      <FilterTabs variant="segments" label="Account access" options={[{ value: 'signin', label: 'Sign in' }, { value: 'create', label: 'Create account' }]} value={tab} onChange={(value) => { setTab(value); action.clearError() }} />
      <h2>{creating ? 'Make yourself at home.' : 'Welcome back.'}</h2><p className="muted">{creating ? 'Your agent is one step away.' : 'Pick up where you left off.'}</p>
      <form className="stack" onSubmit={submit}>
        <FormField label="Email address" type="email" autoComplete="email" placeholder="you@example.com" required value={fields.email} onChange={change('email')} />
        <FormField label="Password" type="password" autoComplete={creating ? 'new-password' : 'current-password'} minLength={8} required placeholder="At least 8 characters" value={fields.password} onChange={change('password')} />
        {creating && <FormField label="Confirm password" type="password" autoComplete="new-password" minLength={8} required value={fields.confirmPassword} onChange={change('confirmPassword')} />}
        {creating && <InfoCallout>Create a signing passkey in Settings. Your demo wallet starts with SGD 200.</InfoCallout>}
        <ActionError error={action.error} />
        <Button type="submit" disabled={action.pending}>{action.pending ? 'Please wait…' : creating ? 'Create account' : 'Sign in'}<Icon name="arrow" size={17} /></Button>
      </form>
      <p className="login-footnote">Demo access only. Use any email and an 8-character password. No real account is created.</p>
      {userState.user && <Button variant="outline" to="/catalogue">Continue as {userState.user.email}</Button>}
    </AsyncState></Card>
  </div>
}
