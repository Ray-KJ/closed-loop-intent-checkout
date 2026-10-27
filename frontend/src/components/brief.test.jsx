import { expect, test, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { AgentWorkspace } from '../pages/AgentPage'
import { ColorAllowlist } from './ColorAllowlist'
import { makeDraft } from '../mocks/agent'
import { updateBrief, updateBriefSizes } from '../lib/brief'
vi.mock('../api', () => ({ isCoreMode: true, isCollectionPreview: false }))
const options = { categories: ['Dress'], sizes: ['M'], colors: ['White', 'Light Blue'], sellers: [], draft: makeDraft(), message: 'Describe your purchase.' }
function render(draft = options.draft) { return renderToStaticMarkup(<MemoryRouter><AgentWorkspace setup={{ ...options, draft }} /></MemoryRouter>) }

test('blank brief renders pending fields, blank quantity and budget, and a blocked review action', () => {
  const html = render()
  expect(html).not.toContain('Not answered yet')
  expect(html).not.toContain('type="search"')
  expect(html).toContain('A few choices are still needed')
  expect(html).toMatch(/disabled=""[^>]*>Review authorization/)
  expect(html).not.toContain('value="60"')
  expect(html).toContain('Save brief')
})

test('completed explicit choices enable review and invite optional requirements', () => {
  const draft = [['category', 'Dress'], ['color', null], ['size', null], ['qty', 1], ['max_total', 5000]].reduce((value, [field, choice]) => updateBrief(value, field, choice), makeDraft())
  const html = render(draft)
  expect(html).toContain('Ready to review')
  expect(html).not.toMatch(/disabled=""[^>]*>Review authorization/)
  expect(html).toContain('optional requirements')
})

test('all catalog colors are shown without search, typing or a palette expansion step', () => {
  const colors = Array.from({ length: 42 }, (_, index) => `Color ${index}`)
  const html = renderToStaticMarkup(<ColorAllowlist colors={colors} value={['Color 2']} onChange={() => {}} />)
  expect(html.match(/class="color-option /g)).toHaveLength(42)
  expect(html).toContain('Remove color Color 2')
  expect(html).toContain('role="group" aria-label="Available colors"')
  expect(html).not.toContain('Search colors')
  expect(html).not.toContain('type="search"')
  expect(html).not.toContain('Not answered yet')
})

test('multiple accepted sizes allow continued chat while authorization review stays blocked', () => {
  let draft = [['category', 'Dress'], ['color', null], ['size', null], ['qty', 1], ['max_total', 5000]].reduce((value, [field, choice]) => updateBrief(value, field, choice), makeDraft())
  draft = updateBriefSizes(draft, ['S', 'M'])
  const html = renderToStaticMarkup(<MemoryRouter><AgentWorkspace setup={{ ...options, sizes: ['XS', 'S', 'M', 'L', 'XL'], draft }} /></MemoryRouter>)
  expect(html).toContain('Size options (UI preview): M or S')
  expect(html).toContain('You can continue chatting and save this brief')
  expect(html).toMatch(/aria-pressed="true">S<\/button>/)
  expect(html).toMatch(/aria-pressed="true">M<\/button>/)
  expect(html).toMatch(/disabled=""[^>]*>Review authorization/)
  expect(html).not.toMatch(/<textarea[^>]*disabled=""/)
  expect(html).not.toContain('Ready to review')
  expect(html).toContain('Save brief')
})
