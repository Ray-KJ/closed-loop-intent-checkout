import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { getAuthorizations, getAuthorization, revokeAuthorization, runAuthorization, approveCart, watchAuthorization, isCoreMode } from '../api'
import { useResource, useAction } from '../hooks/useResource'
import { Button, Card, PageIntro, AsyncState, EmptyState, StatusPill, InfoCallout, Modal, ActionError } from '../components/ui'
import { AuthorizationSummary } from '../components/AuthorizationSummary'
import { CartReview, AgentProgress } from '../components/CartReview'
import { Icon } from '../components/Icon'
import { money } from '../lib/format'
import { AUTHORIZATION_STATUS as A, modeLabel, TERMINAL_STATES } from '../lib/status'

const notes = {
  DRAFT: 'Review and confirm your requirements before registering the authorization.',
  REGISTERED: 'The brief is confirmed. Sign it with your passkey before starting the agent.',
  APPROVED: 'Your requirements are signed. Start the agent to search and inspect a proposed purchase.',
  FULFILLING: 'Wallet funds are in escrow. Delivery review determines release or refund.',
  COMPLETED: 'Delivery matched the approved purchase. Escrow was released to the seller.',
  COMPLETED_WITH_EXCEPTIONS: 'The cart was explicitly approved with exceptions. Delivery completed and escrow was released.',
  FAILED: 'Delivery did not match. The demo dispute returned escrow to your wallet.',
  EXPIRED: 'This authorization expired before checkout. It can no longer pay for a purchase.',
  REVOKED: 'This authorization was revoked. Any unshipped escrow was returned to the wallet.',
}
export default function AuthorizationsPage() {
  const resource = useResource(getAuthorizations)
  const [params, setParams] = useSearchParams()
  const [modal, setModal] = useState(null)
  const [approvalKey, setApprovalKey] = useState(null)
  const [runningId, setRunningId] = useState(null)
  const [streamError, setStreamError] = useState('')
  const action = useAction()
  const records = resource.data || []
  const selectedId = params.get('id') || records[0]?.intent_id
  const loadSelected = useCallback(() => selectedId ? getAuthorization(selectedId) : Promise.resolve(null), [selectedId])
  const detail = useResource(loadSelected)
  const selected = detail.data
  const reloadDetail = detail.reload
  const reloadList = resource.reload
  useEffect(() => {
    if (!runningId || runningId !== selectedId) return
    let timer
    const stop = watchAuthorization(runningId, (event) => {
      clearTimeout(timer)
      if (['complete', 'completed', 'done', 'failed', 'run.completed', 'run.failed', 'stream.closed'].includes(event.event)) { reloadDetail(); reloadList(); setRunningId(null) }
      else timer = setTimeout(() => { reloadDetail(); reloadList() }, 250)
    }, (error) => { setStreamError(error.message); setRunningId(null); reloadDetail() })
    return () => { clearTimeout(timer); stop() }
  }, [runningId, selectedId, reloadDetail, reloadList])
  async function perform(operation) {
    const result = await action.run(() => operation(selected.intent_id))
    if (result) { setModal(null); resource.reload(); detail.reload(); if (result.run_started) { setStreamError(''); setRunningId(result.intent_id) } }
  }
  const canRevoke = selected?.can_revoke
  return <><PageIntro eyebrow="PERMISSION & CONTROL" title="Your authorizations" action={<Button to="/agent"><Icon name="plus" size={18} />New authorization</Button>}>From a signed brief to a checked purchase. Every step stays visible.</PageIntro>
    <AsyncState resource={resource}>{records.length ? <div className="authorization-layout">
      <aside className="authorization-list" aria-label="Authorization list"><p className="list-label">{records.length} authorizations</p>
        {records.map((mandate) => <button key={mandate.intent_id} className={`authorization-selector ${mandate.intent_id === selectedId ? 'selected' : ''}`} aria-pressed={mandate.intent_id === selectedId} onClick={() => { setParams({ id: mandate.intent_id }); action.clearError() }}>
          <div className="row-between"><span className="authorization-category">{mandate.hard.category || 'Clothing'}</span><StatusPill status={mandate.expired ? A.EXPIRED : mandate.status} /></div>
          <strong>{mandate.raw_request}</strong><span className="authorization-line">{mandate.hard.qty} item(s) · {mandate.hard.max_price === null ? 'No price limit' : `Up to ${money(mandate.hard.max_price)}`}</span><span className="small muted">{modeLabel(mandate.mode)}</span>
        </button>)}
      </aside>
      <AsyncState resource={detail}><div className="stack">{selected && <><Card className="authorization-detail"><div className="card-heading"><div><p className="eyebrow">AUTHORIZATION DETAILS</p><h2>{selected.hard.category || 'Clothing purchase'}</h2><p className="mono small muted">{selected.intent_id}</p></div><Icon name="shield" size={24} /></div>
        <AuthorizationSummary authorization={selected} /><div className="stack mt"><InfoCallout tone={TERMINAL_STATES.includes(selected.status) ? 'neutral' : 'info'}>{selected.expired ? notes.EXPIRED : selected.status === A.APPROVED && selected.run_note ? selected.run_note : notes[selected.status]}</InfoCallout>
          <ActionError error={action.error || streamError} /><div className="actions">
            {!selected.expired && [A.DRAFT, A.REGISTERED].includes(selected.status) && <Button to={`/approve/${selected.intent_id}`}>Review and sign</Button>}
            {!selected.expired && selected.status === A.APPROVED && <Button onClick={() => perform(runAuthorization)} disabled={action.pending || detail.loading || runningId === selectedId}>{action.pending ? 'Searching and checking…' : selected.run_events?.length ? 'Run agent again' : 'Start agent'}<Icon name="spark" size={17} /></Button>}
            {!selected.expired && selected.status === A.APPROVED && selected.mode === 'confirm' && selected.latest_cart && <Button onClick={() => { setApprovalKey(crypto.randomUUID()); setModal('approve') }} disabled={action.pending}>Review and approve cart</Button>}
            {selected.order_id && <Button to={`/orders/${selected.order_id}`} variant="outline">View order<Icon name="arrow" size={17} /></Button>}
            <Button variant="outline" onClick={() => { resource.reload(); detail.reload() }} disabled={action.pending}>Refresh</Button>
            {canRevoke && <Button variant="danger-text" onClick={() => setModal('revoke')} disabled={action.pending}>Revoke authorization</Button>}
          </div>{selected.signature && <p className="small muted"><Icon name="lock" size={14} /> Signed requirements cannot be edited.</p>}
        </div>
      </Card>
        <AgentProgress mandate={selected} /><CartReview key={selected.intent_id} mandate={selected} />
      </>}</div></AsyncState>
    </div> : <Card><EmptyState title="No authorizations yet" action={<Button to="/agent">Create a purchase brief</Button>}>Describe your clothing purchase to start a draft.</EmptyState></Card>}</AsyncState>
    {selected && modal === 'revoke' && <Modal title="Revoke this authorization?" onClose={() => setModal(null)}><p className="muted">This stops future purchases. If the order is already in escrow but has not shipped, the funds return to your wallet. Shipped orders cannot be revoked.</p><ActionError error={action.error} /><div className="actions mt"><Button variant="danger-text" onClick={() => perform(revokeAuthorization)} disabled={action.pending}>Revoke authorization</Button><Button variant="outline" onClick={() => setModal(null)} disabled={action.pending}>Keep authorization</Button></div></Modal>}
    {selected && modal === 'approve' && <Modal title="Approve this exact cart with passkey?" onClose={() => setModal(null)}><p className="muted">You are approving {money(selected.latest_cart.total)} from your wallet into escrow. Review all failed and unverified requirements below before continuing.</p><div className="mt"><CartReview mandate={selected} /></div><InfoCallout title={isCoreMode ? "Signing passkey" : "Simulated passkey"}>{isCoreMode ? "Your device signs the exact cart challenge supplied by Core." : "This demo records approval of this cart’s hash without a real WebAuthn prompt."}</InfoCallout><ActionError error={action.error} /><div className="actions mt"><Button onClick={() => perform((id) => approveCart(id, { idempotencyKey: approvalKey }))} disabled={action.pending}>Approve cart with passkey</Button><Button variant="outline" onClick={() => setModal(null)} disabled={action.pending}>Keep reviewing</Button></div></Modal>}
  </>
}
