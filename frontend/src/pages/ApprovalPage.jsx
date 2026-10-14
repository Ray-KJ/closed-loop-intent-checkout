import { useCallback, useState } from 'react'
import { useNavigate, useParams } from 'react-router'
import { approveAuthorization, registerAuthorization, getAuthorization, updateAuthorization, isCoreMode } from '../api'
import { useAction, useResource } from '../hooks/useResource'
import { useUser } from '../state/useUser'
import { Button, Card, FormField, PageIntro, AsyncState, InfoCallout, ActionError, Modal } from '../components/ui'
import { AuthorizationSummary } from '../components/AuthorizationSummary'
import { Icon } from '../components/Icon'
import { AUTHORIZATION_STATUS as A } from '../lib/status'
import { expiryInputValue, expiryFromInput, expiryDateBounds } from '../lib/authorization'
import { ColorAllowlist } from '../components/ColorAllowlist'
import { StoreAllowlist } from '../components/StoreAllowlist'

export default function ApprovalPage() {
  const { authorizationId } = useParams()
  const loader = useCallback(() => getAuthorization(authorizationId), [authorizationId])
  const resource = useResource(loader)
  const { user } = useUser()
  const action = useAction()
  const navigate = useNavigate()
  const [setupModal, setSetupModal] = useState(false)
  const [editing, setEditing] = useState(null)
  const mandate = resource.data
  async function perform(operation) {
    const result = await action.run(() => operation(authorizationId))
    if (result) resource.reload()
  }
  async function sign() {
    if (!user?.hasPasskey) { setSetupModal(true); return }
    const result = await action.run(() => approveAuthorization(authorizationId))
    if (result) navigate(`/authorizations?id=${authorizationId}`)
  }
  async function save(event) {
    event.preventDefault()
    const result = await action.run(() => updateAuthorization(authorizationId, { hard: editing.hard, soft: editing.soft.filter((item) => item.text.trim()), seller_allowlist: editing.seller_allowlist, expires_at: expiryFromInput(editing.expiryLocal) }))
    if (result) { setEditing(null); resource.reload() }
  }
  return <div className="narrow-page"><PageIntro eyebrow="YOUR PURCHASE PERMISSION" title="Review. Confirm. Sign.">Signing approves your requirements. You start the agent separately after this step.</PageIntro>
    <AsyncState resource={resource}>{mandate && <Card className="approval-card"><div className="approval-heading"><span className="icon-tile"><Icon name="key" size={26} /></span><div><h2>{mandate.hard.category || 'Clothing purchase'}</h2><p className="mono muted small">{authorizationId}</p></div></div>
      <AuthorizationSummary authorization={mandate} /><div className="stack mt"><InfoCallout title={isCoreMode ? "Signing passkey" : "Simulated signing passkey"}>{isCoreMode ? "Your device signs the Core challenge. Signing permission does not start the agent or move funds." : "This demo records a simulated signature. No real WebAuthn prompt or payment is made."}</InfoCallout><ActionError error={action.error} />
        {mandate.status === A.DRAFT && !mandate.expired && <div className="actions"><Button onClick={() => perform(registerAuthorization)} disabled={action.pending}>Confirm brief</Button><Button variant="outline" disabled={action.pending} onClick={() => setEditing({ ...structuredClone(mandate), expiryLocal: expiryInputValue(mandate.expires_at) })}>Edit brief</Button></div>}
        {mandate.status === A.REGISTERED && !mandate.expired && <Button onClick={sign} disabled={action.pending}><Icon name="key" size={18} />{action.pending ? 'Signing…' : 'Sign authorization with passkey'}</Button>}
        {(mandate.expired || ![A.DRAFT, A.REGISTERED].includes(mandate.status)) && <Button to={`/authorizations?id=${authorizationId}`} variant="outline">View authorization</Button>}
      </div>
    </Card>}</AsyncState>
    {setupModal && <Modal title="Set up your signing passkey" onClose={() => setSetupModal(false)}><p className="muted">Your passkey signs the purchase authorization. Stripe setup is not required for the seeded demo wallet.</p><div className="actions mt"><Button to={`/settings?returnTo=${encodeURIComponent(`/approve/${authorizationId}`)}`}>Go to Settings</Button><Button variant="outline" onClick={() => setSetupModal(false)}>Keep reviewing</Button></div></Modal>}
    {editing && <Modal title="Edit authorization draft" onClose={() => setEditing(null)}><DraftEditForm draft={editing} onChange={setEditing} onSubmit={save} pending={action.pending} error={action.error} /></Modal>}
  </div>
}
function DraftEditForm({ draft, onChange, onSubmit, pending, error }) {
  const expiryBounds = expiryDateBounds()
  const update = (key, value) => onChange({ ...draft, hard: { ...draft.hard, [key]: value } })
  return <form className="stack" onSubmit={onSubmit}>
    <FormField label="Category" as="select" value={draft.hard.category || ''} onChange={(event) => update('category', event.target.value || null)}><option value="">Any category</option>{['Trousers', 'T-shirt', 'Dress'].map((value) => <option key={value}>{value}</option>)}</FormField>
    <ColorAllowlist colors={draft.color_options || []} value={draft.hard.color} onChange={(value) => update('color', value)} disabled={pending} />
    <FormField label="Size" as="select" value={draft.hard.size || ''} onChange={(event) => update('size', event.target.value || null)}><option value="">Any size</option>{['XS', 'S', 'M', 'L', 'XL'].map((size) => <option key={size}>{size}</option>)}</FormField>
    <div className="form-grid"><FormField label="Quantity" type="number" min="1" max="99" required value={draft.hard.qty} onChange={(event) => update('qty', Number(event.target.value))} /><FormField label="Total budget (SGD)" type="number" min="0.01" step="0.01" value={draft.hard.max_price === null ? '' : draft.hard.max_price / 100} onChange={(event) => update('max_price', event.target.value === '' ? null : Math.round(Number(event.target.value) * 100))} /></div>
    <FormField label="Text requirements (one per line)" as="textarea" rows={3} value={draft.soft.map((item) => item.text).join('\n')} onChange={(event) => onChange({ ...draft, soft: event.target.value.split('\n').map((text, index) => ({ id: `s${index + 1}`, text })) })} />
    <StoreAllowlist sellers={draft.seller_details} value={draft.seller_allowlist} onChange={(value) => onChange({ ...draft, seller_allowlist: value })} disabled={pending} />
    <FormField label="Authorization expiry date" type="date" required min={expiryBounds.min} max={expiryBounds.max} value={draft.expiryLocal} onInput={(event) => onChange({ ...draft, expiryLocal: event.currentTarget.value })} onChange={(event) => onChange({ ...draft, expiryLocal: event.target.value })} hint="Valid through this Singapore date; expiry must be 1 hour to 30 days from now." />
    <p className="small muted">Requirements, allowed stores and expiry can be edited until you confirm the brief.</p><ActionError error={error} /><Button type="submit" disabled={pending || draft.seller_allowlist?.length === 0 || draft.hard.color?.length === 0}>Save brief</Button>
  </form>
}
