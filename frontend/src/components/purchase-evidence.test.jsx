import { beforeEach, expect, test, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter, Route, Routes } from 'react-router'
import { OrderEvidence } from './OrderEvidence'
import { AgentProgress, SearchResultList } from './AgentProgress'
import OrderDetailPage from '../pages/OrderDetailPage'
import { useResource } from '../hooks/useResource'
import { getOrderRequirements } from '../api'

vi.mock('../api', () => ({ isCoreMode: true, getOrderRequirements: vi.fn(), getOrder: vi.fn(), revokeAuthorization: vi.fn(), markShipped: vi.fn(), markDelivered: vi.fn() }))
vi.mock('../hooks/useResource', () => ({ useResource: vi.fn(), useAction: () => ({ pending: false, error: '', run: vi.fn() }) }))
const resource = (data, error = '') => ({ data, error, loading: false, reload: vi.fn() })
beforeEach(() => { vi.clearAllMocks(); useResource.mockReturnValue(resource(null)) })

function requirements() {
  return { intent_id: 'int_paid', hard: { category: 'T-shirt', color: ['Black'], size: 'M', qty: 2, max_price: 4500 }, unit_max_price: 2500,
    slots: [{ id: 'top', hard: { category: 'T-shirt', qty: 2, max_price: 2500 } }],
    soft: [{ id: 'material', text: 'cotton' }, { id: 'care', text: 'machine washable' }],
    seller_allowlist: ['store_a'], seller_details: [{ seller_id: 'store_a', name: 'Store A' }, { seller_id: 'store_b', name: 'Store B' }],
    verdict: { overall: 'fail', constraints: [{ constraint: 'top.soft.material', result: 'fail', actor: 'llm_judge', evidence: { quote: 'LATEST CART MUST NOT APPEAR', source_field: 'detail_desc' } }] } }
}
function order() {
  return { order_id: 'ord_paid', intent_id: 'int_paid', status: 'COMPLETED_WITH_EXCEPTIONS', mode: 'confirm', amount: 4000,
    escrow: 'RELEASED', seller_id: 'store_a', seller_name: 'Store A', created_at: '2026-10-29T01:00:00Z', shipped_at: '2026-10-29T02:00:00Z', delivered_at: '2026-10-29T03:00:00Z',
    product: { product_id: 'tee', prod_name: 'Purchased tee snapshot', category: 'T-shirt', seller_name: 'Store A' }, variant: { color: 'Black', size: 'M' },
    cart: { seller_id: 'store_a', total: 4000, items: [{ product_id: 'tee', variant_id: 'tee_M', qty: 2, unit_price: 2000 }] }, log: [],
    verdict: { overall: 'exception', cart_hash: 'paid-cart', checked_at: '2026-10-29T00:59:00Z', constraints: [
      { constraint: 'top.hard.max_price', result: 'pass', actor: 'rule_engine', evidence: { field: 'item.unit_price', value: 2000 } },
      { constraint: 'top.soft.material', result: 'pass', actor: 'llm_judge', evidence: { quote: '100% cotton jersey', source_field: 'detail_desc' }, model: 'judge-recorded' },
      { constraint: 'top.soft.care', result: 'exception', actor: 'llm_judge', evidence: { quote: null, source_field: null }, model: null },
      { constraint: 'max_total', result: 'pass', actor: 'rule_engine', evidence: { field: 'cart.total', value: 4000 } },
    ] } }
}

test('order detail displays the purchased verdict and quotes, never the authorization latest verdict', () => {
  useResource.mockReturnValueOnce(resource(order())).mockReturnValue(resource(requirements()))
  const html = renderToStaticMarkup(<MemoryRouter initialEntries={['/orders/ord_paid']}><Routes><Route path="/orders/:orderId" element={<OrderDetailPage />} /></Routes></MemoryRouter>)
  expect(html).toContain('Purchase evidence')
  expect(html).toContain('Purchased tee snapshot')
  expect(html).toContain('100% cotton jersey')
  expect(html).toContain('machine washable')
  expect(html).toContain('Cannot tell')
  expect(html).toContain('No quote available.')
  expect(html).toContain('No model response recorded')
  expect(html).toContain('judge-recorded')
  expect(html).toContain('Unit price ≤ SGD 25.00')
  expect(html).toContain('Total ≤ SGD 45.00')
  expect(html).not.toContain('LATEST CART MUST NOT APPEAR')
  expect(html).not.toContain('from null')
})

test('missing original requirements do not hide the order recorded result or evidence', () => {
  useResource.mockReturnValue(resource(null, 'Not found'))
  const html = renderToStaticMarkup(<OrderEvidence order={order()} />)
  expect(html).toContain('Original requirement labels unavailable')
  expect(html).toContain('Text requirement (material)')
  expect(html).toContain('100% cotton jersey')
  expect(html).toContain('Unit price limit')
  expect(html).not.toContain('Total ≤ SGD 40.00') // paid amount is not the authorized cap
  expect(html).toContain('Retry requirement labels')
})

test('an order with no saved verdict has an explicit empty state and does not fetch requirements', async () => {
  let load
  useResource.mockImplementation((loader) => { load = loader; return resource(null) })
  const html = renderToStaticMarkup(<OrderEvidence order={{ ...order(), verdict: null }} />)
  expect(html).toContain('No purchase check record is available')
  await load()
  expect(getOrderRequirements).not.toHaveBeenCalled()
})

test('evidence quotes and model names render as escaped text', () => {
  const value = order()
  value.verdict.constraints[1].evidence.quote = '<script>untrusted()</script>'
  value.verdict.constraints[1].model = '<img src=x onerror=untrusted()>'
  const html = renderToStaticMarkup(<OrderEvidence order={value} />)
  expect(html).toContain('&lt;script&gt;')
  expect(html).not.toContain('<script>')
  expect(html).not.toContain('<img src=x')
})

function product() {
  return { product_id: 'recorded_tee', prod_name: 'Recorded cotton tee', category: 'T-shirt', seller_id: 'store_a', detail_desc: 'Cotton jersey, relaxed fit.',
    variants: [{ variant_id: 'var_recorded_M', color: 'Black', size: 'M', price: 1200 }] }
}
function event(changes = {}) {
  return { run_id: 'run_a', step: 1, accepted: true, proposal: { kind: 'search', filters: { category: 'T-shirt', color: 'Black', size: 'M', max_price: 2500 }, rationale: 'Search within the signed limits.' },
    results: [product()], rejections: [], at: '2026-10-29T01:00:00Z', ...changes }
}

test('successful search steps expose a collapsed result control and empty searches explain the outcome', () => {
  const html = renderToStaticMarkup(<AgentProgress mandate={{ ...requirements(), run_events: [event(), event({ step: 2, results: [] })] }} />)
  expect(html).toContain('View 1 search result')
  expect(html).toContain('No products returned for this search.')
  expect(html).not.toContain('Recorded cotton tee') // lazy render until expanded
})

test('returned products show the recorded store, listing, variant and minor-unit prices', () => {
  const html = renderToStaticMarkup(<SearchResultList products={[product()]} sellers={requirements().seller_details} />)
  expect(html).toContain('Recorded cotton tee')
  expect(html).toContain('Sold by Store A')
  expect(html).toContain('Cotton jersey, relaxed fit.')
  expect(html).toContain('Black')
  expect(html).toContain('var_recorded_M')
  expect(html).toContain('SGD 12.00')
  expect(html).not.toContain('SGD 1200.00')
})

test('rejected steps show field and quantity explanations and never expose search candidates', () => {
  const rejected = [
    event({ accepted: false, rejections: [{ code: 'invalid_filters', field: 'color' }] }),
    event({ step: 2, accepted: false, proposal: { kind: 'pick', items: [{ slot: 'top', variant_id: 'var_recorded_M', qty: 3 }], rationale: 'Pick' }, rejections: [{ code: 'qty_mismatch', item: 0 }] }),
  ]
  const html = renderToStaticMarkup(<AgentProgress mandate={{ ...requirements(), run_events: rejected }} />)
  expect(html).toContain('The color filter is invalid.')
  expect(html).toContain('quantity 3 was proposed; the authorization requires 2')
  expect(html).not.toContain('View 1 search result')
  expect(html).not.toContain('Recorded cotton tee')
})

test('listing text and unsupported action details never become executable markup', () => {
  const value = product()
  value.prod_name = '<script>product()</script>'
  value.detail_desc = '<img src=x onerror=listing()>'
  const html = renderToStaticMarkup(<SearchResultList products={[value]} />)
  expect(html).toContain('&lt;script&gt;')
  expect(html).not.toContain('<script>')
  expect(html).not.toContain('<img src=x')
  const progress = renderToStaticMarkup(<AgentProgress mandate={{ run_events: [event({ accepted: false, proposal: { kind: '<script>action()</script>' }, rejections: [{ code: 'unknown_kind' }] })] }} />)
  expect(progress).not.toContain('<script>')
  expect(progress).toContain('It was not executed.')
})

test('agent reasoning uses dollar labels without changing recorded proposals or rendering markup', () => {
  const value = event({ proposal: { kind: 'pick', variant_id: 'var_recorded_M', qty: 1, rationale: '<script>untrusted()</script> 3999 cents is within the 4000-cent per-unit cap.' } })
  const original = structuredClone(value)
  const html = renderToStaticMarkup(<AgentProgress mandate={{ run_events: [value] }} />)
  expect(html).toContain('SGD 39.99 is within the SGD 40.00 per-unit cap.')
  expect(html).not.toContain('3999 cents')
  expect(html).toContain('&lt;script&gt;')
  expect(html).not.toContain('<script>')
  expect(value).toEqual(original)
})
