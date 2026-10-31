import { beforeEach, expect, test, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { CartReview } from './CartReview'
import { AuthorizationSummary } from './AuthorizationSummary'
import { BudgetFields } from './BudgetFields'
import { DemoPriceControl } from './DemoPriceControl'
import { useResource } from '../hooks/useResource'

vi.mock('../api', () => ({ isCoreMode: true, getProduct: vi.fn(), getProducts: vi.fn(), setDemoPrice: vi.fn() }))
vi.mock('../hooks/useResource', () => ({ useResource: vi.fn(), useAction: () => ({ pending: false, error: '', run: vi.fn() }) }))

beforeEach(() => useResource.mockReturnValue({ data: null, loading: false, error: '', reload: vi.fn() }))

function mandate() {
  return { raw_request: 'Two cotton tees', mode: 'confirm', hard: { category: 'T-shirt', color: ['Black'], size: 'M', qty: 2, max_price: 4500 }, unit_max_price: 2500,
    slots: [{ id: 'slot1', hard: { max_price: 2500 } }], soft: [{ id: 's1', text: 'cotton' }], seller_allowlist: null, expires_at: '2026-10-30T16:00:00Z', status: 'APPROVED',
    latest_cart: { items: [{ product_id: 'tee', variant_id: 'tee_M', unit_price: 2000, qty: 2 }], total: 4000, seller_id: 'sel_03' },
    verdict: { overall: 'exception', constraints: [{ constraint: 'slot1.soft.s1', result: 'exception', actor: 'llm_judge', evidence: { quote: null, source_field: null }, model: null }] } }
}

test.each([{ quote: null, source_field: null }, null, undefined])('an unavailable judge renders cannot tell and no quote without crashing: %j', (evidence) => {
  const value = mandate()
  value.verdict.constraints[0].evidence = evidence
  const html = renderToStaticMarkup(<CartReview mandate={value} />)
  expect(html).toContain('Cannot tell')
  expect(html).toContain('No quote available.')
  expect(html).not.toContain('from null')
  expect(html).toContain('Automatic buying is blocked.')
})

test('a genuine judge quote keeps its text and source visible', () => {
  const value = mandate()
  value.verdict.constraints[0] = { ...value.verdict.constraints[0], evidence: { quote: '100% cotton', source_field: 'detail_desc' }, result: 'pass', model: 'judge-model' }
  const html = renderToStaticMarkup(<CartReview mandate={value} />)
  expect(html).toContain('100% cotton')
  expect(html).toContain('from detail_desc')
  expect(html).not.toContain('No quote available.')
})

test('the form hides unit-price controls while the signed summary retains explicit independent caps', () => {
  const value = mandate()
  const summary = renderToStaticMarkup(<AuthorizationSummary authorization={value} />)
  expect(summary).toMatch(/Per-item price cap[\s\S]*25\.00/)
  expect(summary).toMatch(/Total budget[\s\S]*45\.00/)
  const fields = renderToStaticMarkup(<BudgetFields draft={value} onChange={() => {}} />)
  expect(fields).not.toContain('value="25"')
  expect(fields).not.toContain('Advanced:')
  expect(fields).not.toContain('Per-item price cap (SGD)')
  expect(fields).toContain('value="45"')
  const unitOnly = renderToStaticMarkup(<AuthorizationSummary authorization={{ ...value, hard: { ...value.hard, max_price: null } }} />)
  expect(unitOnly).toMatch(/Total budget<\/dt><dd>No limit/)
  expect(unitOnly).toMatch(/Per-item price cap[\s\S]*25\.00/)
})

test('review labels the actual unit and cart limits independently', () => {
  const value = mandate()
  value.verdict.constraints = [
    { constraint: 'slot1.hard.max_price', result: 'pass', actor: 'rule_engine', evidence: { value: 2000 } },
    { constraint: 'max_total', result: 'pass', actor: 'rule_engine', evidence: { value: 4000 } },
  ]
  const html = renderToStaticMarkup(<CartReview mandate={value} />)
  expect(html).toMatch(/Unit price ≤[^<]*25\.00/)
  expect(html).toMatch(/Total ≤[^<]*45\.00/)
})

test('price control starts unselected even if the last cart is the trap, and identifies each selectable variant', () => {
  const product = (id, name, variant, price) => ({ product_id: id, prod_name: name, seller_name: 'Relay Clothing', variants: [{ variant_id: variant, color: 'Dark Blue', size: 'M', price }] })
  useResource.mockReturnValue({ data: { products: [product('trap', 'Look-alike jogger', 'trap_M', 3499), product('real', 'Mike jogger', 'var_0525500003_M', 4999)] }, loading: false, error: '', reload: vi.fn() })
  const html = renderToStaticMarkup(<DemoPriceControl variantId="trap_M" onChanged={() => {}} />)
  expect(html).toContain('value="" selected=""')
  expect(html).not.toContain('value="trap_M" selected=""')
  expect(html).not.toContain('value="var_0525500003_M" selected=""')
  expect(html).toContain('Mike jogger · Dark Blue · M · Relay Clothing')
  expect(html).toContain('var_0525500003_M')
  expect(html).toMatch(/disabled="">Set demo price/)
})

test('same-name real and planted products have price-first labels with an explicit demo-copy marker', () => {
  const product = (product_id, variant_id, price) => ({ product_id, prod_name: 'Mike jogger', seller_name: 'Relay Clothing', variants: [{ variant_id, price, color: 'Dark Blue', size: 'M' }] })
  useResource.mockReturnValue({ data: { products: [product('real', 'var_0525500003_M', 4999), product('trap', 'var_demo_0525500003_M', 4499)] }, loading: false, error: '', reload: vi.fn() })
  const html = renderToStaticMarkup(<DemoPriceControl onChanged={() => {}} />)
  expect(html).toContain('SGD 49.99 · var_0525500003_M · Mike jogger')
  expect(html).toContain('SGD 44.99 · Demo copy · var_demo_0525500003_M · Mike jogger')
  expect(html).not.toContain('Demo copy · var_0525500003_M')
})

test('a retained cart is explicitly identified after a newer run finds no match', () => {
  const value = { ...mandate(), status: 'APPROVED', latest_run: { state: 'completed', outcome: 'no_match' } }
  const html = renderToStaticMarkup(<CartReview mandate={value} />)
  expect(html).toContain('Cart from an earlier run')
  expect(html).toContain('not a result from the latest run')
  expect(html).toContain('checks its price and stock again before payment')
  expect(renderToStaticMarkup(<CartReview mandate={{ ...value, order_id: 'paid' }} />)).not.toContain('Cart from an earlier run')
})

test('a running confirm-mode agent shows why approval is unavailable', () => {
  const html = renderToStaticMarkup(<CartReview mandate={{ ...mandate(), latest_run: { state: 'running' } }} />)
  expect(html).toContain('Agent run in progress')
  expect(html).toContain('Cart approval is unavailable until the agent finishes')
})
