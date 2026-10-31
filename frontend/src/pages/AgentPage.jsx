import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { getAgentSetup, sendAgentMessage, saveAgentDraft, clearAgentDraft, createAuthorization, isCoreMode, isCollectionPreview } from '../api'
import { useAction, useResource } from '../hooks/useResource'
import { Button, Card, FormField, InfoCallout, PageIntro, AsyncState, ActionError } from '../components/ui'
import { ProductVisual } from '../components/ProductVisual'
import { Icon } from '../components/Icon'
import { expiryInputValue, expiryFromInput, expiryDateBounds, validateExpiry } from '../lib/authorization'
import { briefReadiness, briefSummary, isConfirmed, missingLabel, normalizeBrief, resolvePurchaseSwitch, updateBrief } from '../lib/brief'
import { makeDraft, welcomeMessage } from '../mocks/agent'
import { ColorAllowlist } from '../components/ColorAllowlist'
import { StoreAllowlist } from '../components/StoreAllowlist'
import { BudgetFields } from '../components/BudgetFields'
import { SizeSelector } from '../components/SizeSelector'
import { storeControlReply } from '../lib/storeGuidance'

export default function AgentPage() {
  const [params] = useSearchParams()
  const productId = params.get('product')
  const variantId = params.get('variant')
  const loader = useCallback(() => getAgentSetup(productId, variantId), [productId, variantId])
  const resource = useResource(loader)
  return <><PageIntro eyebrow="BUY WITH AGENT" title="A good purchase starts with a clear brief.">Tell us what you need, or fill in the form. Check your choices before signing permission to shop.</PageIntro>
    <AsyncState resource={resource}>{resource.data && <AgentWorkspace key={`${productId || 'new'}-${variantId || ''}`} setup={resource.data} />}</AsyncState>
  </>
}
export function AgentWorkspace({ setup }) {
  const [draft, setDraft] = useState(() => normalizeBrief(setup.draft))
  const [messages, setMessages] = useState(setup.messages || [{ role: 'agent', text: setup.message }])
  const [message, setMessage] = useState('')
  const [condition, setCondition] = useState('')
  const [expiryLocal, setExpiryLocal] = useState(() => expiryInputValue(setup.draft.expires_at))
  const expiryBounds = expiryDateBounds()
  const chat = useAction()
  const action = useAction()
  const [saved, setSaved] = useState(false)
  const navigate = useNavigate()
  const chatLog = useRef(null)
  useEffect(() => { if (chatLog.current) chatLog.current.scrollTop = chatLog.current.scrollHeight }, [messages])
  const busy = chat.pending || action.pending
  const readiness = briefReadiness(draft, setup)
  const summary = briefSummary(draft)
  let expiryError = ''
  try { validateExpiry(expiryFromInput(expiryLocal)) } catch (error) { expiryError = error.message }
  const update = (next) => { setSaved(false); action.clearError(); chat.clearError(); setDraft(next) }
  const edit = (field, value, confirmed = true) => update(updateBrief(draft, field, value, { confirmed }))
  function confirmSuggestions() {
    let next = draft
    for (const field of ['category', 'color', 'size']) if (draft.hard[field] !== null) next = updateBrief(next, field, draft.hard[field])
    update({ ...next, needs_reconfirmation: false })
  }
  async function send(event) {
    event.preventDefault()
    const text = message.trim()
    if (!text || busy) return
    chat.clearError()
    const storeReply = storeControlReply(text, setup.sellers)
    const response = storeReply ? { reply: storeReply } : await chat.run(() => sendAgentMessage(text, draft))
    if (response) {
      setMessages((current) => [...current, { role: 'user', text }, { role: 'agent', text: response.reply }])
      if (response.patch) setDraft((current) => ({ ...current, ...response.patch }))
      setMessage(''); setSaved(false)
    }
  }
  function onMessageKeyDown(event) {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return
    event.preventDefault()
    if (!event.repeat) event.currentTarget.form?.requestSubmit()
  }
  async function save(event) {
    event.preventDefault()
    const result = await action.run(() => saveAgentDraft({ ...draft, raw_request: summary, expires_at: expiryFromInput(expiryLocal) }, messages))
    if (result) setSaved(true)
  }
  async function review() {
    if (isCollectionPreview || !readiness.ready || expiryError || busy) return
    const mandate = await action.run(() => createAuthorization({ ...draft, raw_request: summary, expires_at: expiryFromInput(expiryLocal) }))
    if (mandate) navigate(`/approve/${mandate.intent_id}`)
  }
  async function reset() {
    const result = await action.run(async () => { await clearAgentDraft(); return true })
    if (!result) return
    const next = makeDraft()
    setDraft(next); setMessages([{ role: 'agent', text: welcomeMessage }]); setMessage(''); setCondition('')
    setExpiryLocal(expiryInputValue(next.expires_at)); setSaved(false); chat.clearError()
    navigate('/agent', { replace: true })
  }
  return <div className="agent-layout">
    <Card className="chat-panel"><div className="chat-heading"><span className="agent-avatar"><Icon name="spark" size={22} /></span><div><h2>Your buying agent</h2><p><span className="online-dot" />{isCollectionPreview ? 'Live model · test mode' : isCoreMode ? 'Connected to Core' : 'Local demo · Simulated parser'}</p></div></div>
      {isCollectionPreview && <div className="chat-preview-note"><InfoCallout title="Live LLM test">Chat uses the real model and current catalog options. You can test requirements and save a separate preview brief. Purchasing and signing are disabled.</InfoCallout></div>}
      {setup.product && draft.referenceProductId === setup.product.product_id && <div className="chat-product"><ProductVisual product={setup.product} small /><div><small className="muted">OPTIONAL STARTING POINT</small><strong>{setup.product.prod_name}</strong><span>Sold by {setup.product.seller_name}</span><span>Confirm suggested options below. Listing prices do not set your budget.</span></div></div>}
      <div className="chat-messages" ref={chatLog} role="log" aria-label="Conversation" aria-live="polite">{messages.map((entry, index) => <div key={index} className={`message message-${entry.role}`}><span>{entry.role === 'agent' ? 'RELAY AGENT' : 'YOU'}</span><p>{entry.text}</p></div>)}</div>
      <form className="chat-compose" onSubmit={send}><FormField label="Describe your purchase" as="textarea" rows={3} placeholder="For example, light-colored joggers…" value={message} onChange={(event) => setMessage(event.target.value)} onKeyDown={onMessageKeyDown} disabled={busy} />
        <div className="row-between"><span className="small muted">Enter to send · Shift + Enter for a new line.</span><Button type="submit" disabled={busy || !message.trim()} aria-label="Send message"><Icon name="arrow" /></Button></div><ActionError error={chat.error} />
      </form>
      <p className="small muted">Set store permissions in <a className="text-link" href="#allowed-stores">Allowed stores below</a>.</p>
    </Card>
    <Card className="authorization-draft"><div className="card-heading"><div><p className="eyebrow">YOUR PERMISSION, IN WRITING</p><h2>Purchase brief</h2></div><Button variant="outline" onClick={reset} disabled={busy}>New brief</Button></div>
      <form className="stack" onSubmit={save}>
        <div className="brief-summary" aria-label="Your current purchase"><h3>Your purchase</h3><p>{summary || 'Your confirmed choices will appear here. Start with a message or the fields below.'}</p><small className="muted">Only your current purchase is shown here. The conversation stays in chat.</small></div>
        {(draft.needs_reconfirmation || ['category', 'color', 'size'].some((field) => draft.hard[field] !== null && !isConfirmed(draft, field))) && <InfoCallout title="Confirm your suggested options"><p>These choices need your confirmation. Quantity and budget are yours to set.</p><Button variant="outline" disabled={busy} onClick={confirmSuggestions}>Use suggested category, colors and size</Button></InfoCallout>}
        {draft.collection.status === 'confirm_switch' && <InfoCallout title="A different purchase?"><p>Keep the previous conditions for this clothing category, or clear them and start fresh.</p><div className="actions"><Button disabled={busy} onClick={() => update(resolvePurchaseSwitch(draft, true))}>Keep conditions</Button><Button variant="outline" disabled={busy} onClick={() => update(resolvePurchaseSwitch(draft, false))}>Start fresh</Button></div></InfoCallout>}
        {draft.collection.status === 'out_of_scope' && <InfoCallout tone="warning" title="Choose supported clothing">Your previous brief is preserved. Choose a clothing category below or send a new supported request.</InfoCallout>}
        {draft.needs_size_selection && <InfoCallout title="Choose one size">Your saved brief included multiple sizes. Please select one size below; your other requirements have been kept.</InfoCallout>}
        <fieldset className="brief-fields stack" disabled={busy}>
          <div className="form-grid"><FormField label="Category" as="select" value={draft.hard.category || ''} onChange={(event) => edit('category', event.target.value || null, Boolean(event.target.value))} hint={!isConfirmed(draft, 'category') ? 'Please choose or confirm a category.' : undefined}><option value="">Choose a category</option>{setup.categories.map((category) => <option key={category}>{category}</option>)}</FormField>
            <FormField label="Quantity" type="number" min="1" max="99" step="1" placeholder="How many?" value={draft.hard.qty ?? ''} onChange={(event) => edit('qty', event.target.value === '' ? null : Number(event.target.value), event.target.value !== '')} /></div>
          <ColorAllowlist colors={setup.colors} value={draft.hard.color} confirmed={isConfirmed(draft, 'color')} onChange={(value, confirmed = true) => edit('color', value, confirmed)} />
          <SizeSelector sizes={setup.sizes} value={draft.hard.size} confirmed={isConfirmed(draft, 'size')} onChange={(value, confirmed) => edit('size', value, confirmed)} />
          <BudgetFields draft={draft} onChange={update} onFieldChange={(field, value) => edit(field, value, value !== null)} />
          <div><h3 className="field-label">Additional requirements <span className="muted small">Optional</span></h3><ul className="editable-conditions">{draft.soft.map((item) => <li key={item.id}><Icon name="shield" size={15} /><span>{item.text}</span><button type="button" className="icon-button" aria-label={`Remove requirement: ${item.text}`} onClick={() => update({ ...draft, soft: draft.soft.filter((entry) => entry.id !== item.id) })}><Icon name="close" size={16} /></button></li>)}</ul>
            {!draft.soft.length && <p className="small muted">Add material, fit or care requirements if you wish.</p>}
            <div className="add-condition"><FormField label="Add a text requirement" placeholder="For example, cotton or relaxed fit" value={condition} onChange={(event) => setCondition(event.target.value)} /><Button variant="outline" aria-label="Add requirement" disabled={!condition.trim()} onClick={() => { update({ ...draft, soft: [...draft.soft, { id: `s_${crypto.randomUUID().slice(0, 8)}`, text: condition.trim() }] }); setCondition('') }}><Icon name="plus" /></Button></div>
          </div>
          <div id="allowed-stores"><StoreAllowlist sellers={setup.sellers} value={draft.seller_allowlist} onChange={(value) => update({ ...draft, seller_allowlist: value })} /></div>
          <FormField label="Authorization expiry date" type="date" value={expiryLocal} min={expiryBounds.min} max={expiryBounds.max} error={expiryError} onChange={(event) => { setExpiryLocal(event.currentTarget.value); setSaved(false) }} hint="Valid through the selected Singapore date; expiry must be 1 hour to 30 days from now." />
          <fieldset className="mode-fieldset"><legend>How should your agent buy?</legend>
            {[['autonomous', 'Buy automatically', 'Checkout only when every requirement passes.'], ['confirm', 'Confirm before paying', 'Inspect the cart and evidence before approving payment.']].map(([mode, title, description]) => <label key={mode} className={`mode-option ${draft.mode === mode ? 'selected' : ''}`}><input type="radio" name="mode" checked={draft.mode === mode} onChange={() => update({ ...draft, mode })} /><span><strong>{title}</strong><small>{description}</small></span></label>)}
          </fieldset>
        </fieldset>
        <div className={`brief-readiness ${readiness.ready ? 'is-ready' : ''}`} id="brief-readiness" role="status">{readiness.ready ? <><strong>Ready to review</strong><p>{isCollectionPreview ? 'Your requirements are complete. You can keep testing or start a new brief; purchasing and signing stay disabled.' : 'Check your choices and sign the authorization. You can still add optional requirements in chat.'}</p></> : <><strong>A few choices are still needed</strong><ul>{readiness.missing.map((path) => <li key={path}>{missingLabel(path)}</li>)}</ul></>}</div>
        {saved && <InfoCallout tone="success" title="Purchase brief saved">Your unfinished or complete brief and conversation are saved on this device. No authorization has been signed.</InfoCallout>}
        <ActionError error={action.error} /><div className="brief-actions"><Button type="submit" variant="outline" disabled={busy}>Save brief</Button><Button onClick={review} aria-describedby="brief-readiness" disabled={isCollectionPreview || busy || !readiness.ready || Boolean(expiryError) || draft.seller_allowlist?.length === 0}>{isCollectionPreview ? 'Preview only · purchasing disabled' : 'Review authorization'} <Icon name="arrow" size={16} /></Button></div>
        <p className="small muted">Reviewing does not start a purchase. Permission begins only after you confirm and sign.</p>
      </form>
    </Card>
  </div>
}
