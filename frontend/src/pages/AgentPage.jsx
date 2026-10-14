import { useCallback, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { getAgentSetup, sendAgentMessage, saveAgentDraft, createAuthorization, isCoreMode } from '../api'
import { useAction, useResource } from '../hooks/useResource'
import { Button, Card, FormField, InfoCallout, PageIntro, AsyncState, ActionError } from '../components/ui'
import { ProductVisual } from '../components/ProductVisual'
import { Icon } from '../components/Icon'
import { AGENT_MODE } from '../lib/status'
import { expiryInputValue, expiryFromInput, expiryDateBounds } from '../lib/authorization'
import { ColorAllowlist } from '../components/ColorAllowlist'
import { StoreAllowlist } from '../components/StoreAllowlist'

export default function AgentPage() {
  const [params] = useSearchParams()
  const productId = params.get('product')
  const variantId = params.get('variant')
  const loader = useCallback(() => getAgentSetup(productId, variantId), [productId, variantId])
  const resource = useResource(loader)
  return <><PageIntro eyebrow="BUY WITH AGENT" title="A good purchase starts with a clear brief.">Describe the clothing you need. Review the requirements, then sign your authorization.</PageIntro>
    <AsyncState resource={resource}>{resource.data && <AgentWorkspace key={`${productId || 'new'}-${variantId || ''}`} setup={resource.data} />}</AsyncState>
  </>
}
function AgentWorkspace({ setup }) {
  const [draft, setDraft] = useState(setup.draft)
  const [messages, setMessages] = useState(setup.messages || [{ role: 'agent', text: setup.message }])
  const [message, setMessage] = useState('')
  const [condition, setCondition] = useState('')
  const [expiryLocal, setExpiryLocal] = useState(() => expiryInputValue(setup.draft.expires_at))
  const expiryBounds = expiryDateBounds()
  const chat = useAction()
  const action = useAction()
  const [saved, setSaved] = useState(false)
  const navigate = useNavigate()
  const update = (key, value) => { setSaved(false); setDraft((current) => ({ ...current, [key]: value })) }
  const updateHard = (key, value) => { setSaved(false); setDraft((current) => ({ ...current, hard: { ...current.hard, [key]: value } })) }
  const updateExpiry = (event) => { setExpiryLocal(event.currentTarget.value); setSaved(false) }
  async function send(event) {
    event.preventDefault()
    const text = message.trim()
    if (!text) return
    const response = await chat.run(() => sendAgentMessage(text, draft))
    if (response) {
      setMessages((current) => [...current, { role: 'user', text }, { role: 'agent', text: response.reply }])
      setDraft((current) => ({ ...current, ...response.patch }))
      setMessage('')
      setSaved(false)
    }
  }
  async function save(event) {
    event.preventDefault()
    const result = await action.run(() => saveAgentDraft({ ...draft, expires_at: expiryFromInput(expiryLocal) }, messages))
    if (result) setSaved(true)
  }
  async function review() {
    const mandate = await action.run(() => createAuthorization({ ...draft, expires_at: expiryFromInput(expiryLocal) }))
    if (mandate) navigate(`/approve/${mandate.intent_id}`)
  }
  return <div className="agent-layout">
    <Card className="chat-panel"><div className="chat-heading"><span className="agent-avatar"><Icon name="spark" size={22} /></span><div><h2>Your buying agent</h2><p><span className="online-dot" />{isCoreMode ? 'Connected to Core' : 'Demo parser · No live AI connection'}</p></div></div>
      {setup.product && <div className="chat-product"><ProductVisual product={setup.product} small /><div><small className="muted">STARTING POINT</small><strong>{setup.product.prod_name}</strong><span>Sold by {setup.product.seller_name}</span><span>Review the requirements before signing.</span></div></div>}
      <div className="chat-messages" role="log" aria-label="Conversation" aria-live="polite">{messages.map((entry, index) => <div key={index} className={`message message-${entry.role}`}><span>{entry.role === 'agent' ? 'RELAY AGENT' : 'YOU'}</span><p>{entry.text}</p></div>)}</div>
      <form className="chat-compose" onSubmit={send}><FormField label="Describe your purchase" as="textarea" rows={3} placeholder="Navy cotton joggers, size M, under SGD 60, relaxed fit…" value={message} onChange={(event) => setMessage(event.target.value)} disabled={chat.pending} />
        <div className="row-between"><span className="small muted">Your agent suggests. You set the requirements.</span><Button type="submit" disabled={chat.pending || !message.trim()} aria-label="Send message"><Icon name="arrow" /></Button></div><ActionError error={chat.error} />
      </form>
    </Card>
    <Card className="authorization-draft"><div className="card-heading"><div><p className="eyebrow">YOUR PERMISSION, IN WRITING</p><h2>Authorization draft</h2></div><span className="draft-label">Draft</span></div>
      <form className="stack" onSubmit={save}>
        <FormField label="Your request" as="textarea" rows={2} required maxLength={500} value={draft.raw_request} onChange={(event) => update('raw_request', event.target.value)} hint="Describe the purchase, then review the structured requirements below." />
        <div className="form-grid"><FormField label="Category" as="select" value={draft.hard.category || ''} onChange={(event) => updateHard('category', event.target.value || null)}><option value="">Any clothing category</option>{setup.categories.map((category) => <option key={category}>{category}</option>)}</FormField>
          <FormField label="Quantity" type="number" min="1" max="99" step="1" required value={draft.hard.qty || ''} onChange={(event) => updateHard('qty', Number(event.target.value))} /></div>
        <ColorAllowlist colors={setup.colors} value={draft.hard.color} onChange={(value) => updateHard('color', value)} disabled={action.pending || chat.pending} />
        <FormField label="Size" as="select" value={draft.hard.size || ''} onChange={(event) => updateHard('size', event.target.value || null)} hint="Choose a size directly."><option value="">Any size</option>{['XS', 'S', 'M', 'L', 'XL'].map((size) => <option key={size}>{size}</option>)}</FormField>
        <FormField label="Total purchase budget (SGD)" type="number" min="0.01" step="0.01" value={draft.hard.max_price === null ? '' : draft.hard.max_price / 100} onChange={(event) => updateHard('max_price', event.target.value === '' ? null : Math.round(Number(event.target.value) * 100))} hint="Covers the total for this single-product purchase. Leave blank for no price limit." />
        <div><h3 className="field-label">Requirements needing evidence</h3><ul className="editable-conditions">{draft.soft.map((item) => <li key={item.id}><Icon name="shield" size={15} /><span>{item.text}</span><button type="button" className="icon-button" aria-label={`Remove requirement: ${item.text}`} onClick={() => update('soft', draft.soft.filter((entry) => entry.id !== item.id))}><Icon name="close" size={16} /></button></li>)}</ul>
          {!draft.soft.length && <p className="small muted">Add material or fit requirements if needed.</p>}
          <div className="add-condition"><FormField label="Add a text requirement" placeholder="For example, cotton or relaxed fit" value={condition} onChange={(event) => setCondition(event.target.value)} /><Button variant="outline" aria-label="Add requirement" disabled={!condition.trim()} onClick={() => { update('soft', [...draft.soft, { id: `s_${crypto.randomUUID().slice(0, 8)}`, text: condition.trim() }]); setCondition('') }}><Icon name="plus" /></Button></div>
        </div>
        <StoreAllowlist sellers={setup.sellers} value={draft.seller_allowlist} onChange={(value) => update('seller_allowlist', value)} disabled={action.pending} />
        <FormField label="Authorization expiry date" type="date" required value={expiryLocal} min={expiryBounds.min} max={expiryBounds.max} onInput={updateExpiry} onChange={updateExpiry} hint="Valid through the selected Singapore date; expiry must be 1 hour to 30 days from now." />
        <fieldset className="mode-fieldset"><legend>How should your agent buy?</legend>
          <label className={`mode-option ${draft.mode === AGENT_MODE.AUTO ? 'selected' : ''}`}><input type="radio" name="mode" checked={draft.mode === AGENT_MODE.AUTO} onChange={() => update('mode', AGENT_MODE.AUTO)} /><span><strong>Buy automatically</strong><small>Checkout only when every requirement passes.</small></span></label>
          <label className={`mode-option ${draft.mode === AGENT_MODE.CONFIRM ? 'selected' : ''}`}><input type="radio" name="mode" checked={draft.mode === AGENT_MODE.CONFIRM} onChange={() => update('mode', AGENT_MODE.CONFIRM)} /><span><strong>Confirm before paying</strong><small>Inspect the selected cart and evidence, then approve with your passkey.</small></span></label>
        </fieldset>
        <InfoCallout title="You choose when permission ends">Permission ends at midnight after your selected date in Singapore time. Confirming the brief locks the expiry; signing does not extend it. Wallet funds move into escrow only at checkout.</InfoCallout>
        {saved && <div role="status"><InfoCallout tone="success" title="Purchase brief saved">Your requirements and permissions are saved on this device. You can return to edit them. No authorization has been signed.</InfoCallout></div>}
        <ActionError error={action.error} /><Button type="submit" disabled={action.pending || chat.pending || draft.seller_allowlist?.length === 0 || draft.hard.color?.length === 0}><Icon name="key" size={18} />{action.pending ? 'Please wait…' : 'Save purchase brief'}</Button>
        <Button onClick={review} disabled={action.pending || chat.pending || draft.seller_allowlist?.length === 0 || draft.hard.color?.length === 0}><Icon name="key" size={18} />Review authorization</Button>
      </form>
    </Card>
  </div>
}
