import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { getAuthorizations, revokeAuthorization } from '../api'
import { useResource, useAction } from '../hooks/useResource'
import { Button, Card, PageIntro, AsyncState, EmptyState, StatusPill, InfoCallout, Modal, ActionError } from '../components/ui'
import { AuthorizationSummary } from '../components/AuthorizationSummary'
import { Icon } from '../components/Icon'
import { money } from '../lib/format'
import { AUTHORIZATION_STATUS as A, modeLabel, TERMINAL_STATES } from '../lib/status'

const notes = {
  DRAFT: 'Review and confirm your requirements before registering the authorization.',
  REGISTERED: 'The brief is confirmed. Sign it with your passkey before starting the agent.',
  APPROVED: 'Your requirements are signed and fixed. This permission can be revoked before payment.',
  FULFILLING: 'Wallet funds are in escrow. Delivery review determines release or refund.',
  COMPLETED: 'Delivery matched the approved purchase. Escrow was released to the seller.',
  COMPLETED_WITH_EXCEPTIONS: 'The cart was explicitly approved with exceptions. Delivery completed and escrow was released.',
  FAILED: 'Delivery did not match. The demo dispute returned escrow to your wallet.',
  EXPIRED: 'This authorization expired before checkout. It can no longer pay for a purchase.',
  REVOKED: 'This authorization was revoked and cannot authorize a future purchase.',
}
export default function AuthorizationsPage() {
  const resource = useResource(getAuthorizations)
  const [params, setParams] = useSearchParams()
  const [modal, setModal] = useState(null)
  const action = useAction()
  const records = resource.data || []
  const selected = records.find((item) => item.intent_id === params.get('id')) || records[0]
  async function perform(operation) {
    const result = await action.run(() => operation(selected.intent_id))
    if (result) { setModal(null); resource.reload() }
  }
  const canRevoke = selected?.can_revoke
  return <><PageIntro eyebrow="PERMISSION & CONTROL" title="Your authorizations" action={<Button to="/agent"><Icon name="plus" size={18} />New authorization</Button>}>From a signed brief to a checked purchase. Every step stays visible.</PageIntro>
    <AsyncState resource={resource}>{records.length ? <div className="authorization-layout">
      <aside className="authorization-list" aria-label="Authorization list"><p className="list-label">{records.length} authorizations</p>
        {records.map((mandate) => <button key={mandate.intent_id} className={`authorization-selector ${mandate.intent_id === selected.intent_id ? 'selected' : ''}`} aria-pressed={mandate.intent_id === selected.intent_id} onClick={() => { setParams({ id: mandate.intent_id }); action.clearError() }}>
          <div className="row-between"><span className="authorization-category">{mandate.hard.category || 'Clothing'}</span><StatusPill status={mandate.status} /></div>
          <strong>{mandate.raw_request}</strong><span className="authorization-line">{mandate.hard.qty} item(s) · {mandate.hard.max_price === null ? 'No price limit' : `Up to ${money(mandate.hard.max_price)}`}</span><span className="small muted">{modeLabel(mandate.mode)}</span>
        </button>)}
      </aside>
      <div className="stack"><Card className="authorization-detail"><div className="card-heading"><div><p className="eyebrow">AUTHORIZATION DETAILS</p><h2>{selected.hard.category || 'Clothing purchase'}</h2><p className="mono small muted">{selected.intent_id}</p></div><Icon name="shield" size={24} /></div>
        <AuthorizationSummary authorization={selected} /><div className="stack mt"><InfoCallout tone={TERMINAL_STATES.includes(selected.status) ? 'neutral' : 'info'}>{notes[selected.status]}</InfoCallout>
          <ActionError error={action.error} /><div className="actions">
            {[A.DRAFT, A.REGISTERED].includes(selected.status) && <Button to={`/approve/${selected.intent_id}`}>Review and sign</Button>}
            {selected.order_id && <Button to={`/orders/${selected.order_id}`} variant="outline">View order<Icon name="arrow" size={17} /></Button>}
            {canRevoke && <Button variant="danger-text" onClick={() => setModal('revoke')} disabled={action.pending}>Revoke authorization</Button>}
          </div>{selected.signature && <p className="small muted"><Icon name="lock" size={14} /> Signed requirements cannot be edited.</p>}
        </div>
      </Card>
      </div>
    </div> : <Card><EmptyState title="No authorizations yet" action={<Button to="/agent">Create a purchase brief</Button>}>Describe your clothing purchase to start a draft.</EmptyState></Card>}</AsyncState>
    {modal === 'revoke' && <Modal title="Revoke this authorization?" onClose={() => setModal(null)}><p className="muted">This stops future purchases under this authorization. Your wallet balance will not change.</p><ActionError error={action.error} /><div className="actions mt"><Button variant="danger-text" onClick={() => perform(revokeAuthorization)} disabled={action.pending}>Revoke authorization</Button><Button variant="outline" onClick={() => setModal(null)} disabled={action.pending}>Keep authorization</Button></div></Modal>}
  </>
}
