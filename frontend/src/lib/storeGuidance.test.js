import { expect, test, vi } from 'vitest'
import { collectWithStores, storeControlReply, storeSelection } from './storeGuidance'

const sellers = [{ seller_id: 'one', name: 'Relay Clothing' }, { seller_id: 'two', name: 'Studio Basics' }, { seller_id: 'three', name: 'Everyday Apparel' }]

test.each(['Relay Clothing only', 'Only Relay Clothing', 'Please buy only from Relay Clothing', 'shop at Relay Clothing', 'avoid Relay Clothing', 'Relay Clothing and Studio Basics only', 'any store'])('standalone store request gets control guidance: %s', (message) => {
  expect(storeControlReply(message, sellers)).toContain('Allowed stores section below')
  expect(storeControlReply(message, sellers)).toContain('current selection is unchanged')
})

test.each(['只要 Relay Clothing', '只在 Relay Clothing 買', '不限商店'])('Chinese requests get Traditional Chinese guidance: %s', (message) => {
  expect(storeControlReply(message, sellers)).toContain('請在下方')
  expect(storeControlReply(message, sellers)).toContain('目前選擇保持不變')
})

test.each(['black dress, Relay Clothing only', 'Relay Clothing only, size M', 'cat on top', 'SGD 40 total', 'unknown store only', 'I want a book from Relay Clothing'])('clothing edits and other messages still reach the normal parser: %s', (message) => {
  expect(storeControlReply(message, sellers)).toBeNull()
})

test('store names are escaped, and the helper returns no permission update', () => {
  expect(typeof storeControlReply('A+B (Shop) only', [{ name: 'A+B (Shop)' }])).toBe('string')
  expect(storeControlReply('AAAB Shop only', [{ name: 'A+B (Shop)' }])).toBeNull()
  expect(storeControlReply('Relay Clothing only')).toBeNull()
})

test.each([
  'one black M size dress with cat pattern on top and only allow stroe from Relay Clothing',
  'one black M size dress with cat pattern on top, only from Relay Clothing',
  'only from Relay Clothing, one black M size dress with cat pattern on top',
])('mixed request separates clothing from store permission: %s', (message) => {
  const result = storeSelection(message, sellers)
  expect(result.seller_allowlist).toEqual(['one'])
  expect(result.message).toBe('one black M size dress with cat pattern on top')
})

test.each(['Relay Clothing only', 'only allow Relay Clothing', '只從 Relay Clothing 買'])('explicit standalone restriction selects a known store: %s', (message) => {
  expect(storeSelection(message, sellers)).toMatchObject({ seller_allowlist: ['one'], message: '' })
})

test('an explicit store list maps every known store and keeps IDs from the catalog', () => {
  expect(storeSelection('only from Relay Clothing or Studio Basics', sellers).seller_allowlist).toEqual(['one', 'two'])
  expect(storeSelection('only from A+B (Shop)', [{ seller_id: 'escaped', name: 'A+B (Shop)' }]).seller_allowlist).toEqual(['escaped'])
})

test.each([
  'not only from Relay Clothing', 'avoid Relay Clothing', 'if only from Relay Clothing',
  'one dress and only from Unknown Shop', 'only from Relay Clothing and Unknown Shop',
  'a Relay Clothing logo on top', 'one dress and only from Relay Clothing, budget 80',
])('ambiguous, negative and unrecognized clauses cannot change permission: %s', (message) => {
  expect(storeSelection(message, sellers)).toBeNull()
})

test('mixed collection sends only clothing to the model and applies store selection after success', async () => {
  const draft = { seller_allowlist: null, soft: [], collection: { status: 'needs_input' } }
  const collect = vi.fn().mockResolvedValue({ patch: { ...draft, soft: [{ id: 's1', text: 'cat pattern on top' }] }, reply: 'What is your budget?' })
  const result = await collectWithStores('one dress with cat pattern on top and only allow stroe from Relay Clothing', draft, sellers, collect)
  expect(collect).toHaveBeenCalledWith('one dress with cat pattern on top', draft)
  expect(result.patch.seller_allowlist).toEqual(['one'])
  expect(result.patch.soft).toEqual([{ id: 's1', text: 'cat pattern on top' }])
  expect(result.reply).toContain('Allowed stores is now set to Relay Clothing')
  expect(draft.seller_allowlist).toBeNull()
})

test('store-only selection avoids a Groq call and later clothing edits preserve the choice', async () => {
  const draft = { seller_allowlist: null, collection: { status: 'needs_input' } }
  const collect = vi.fn()
  const selected = await collectWithStores('Relay Clothing only', draft, sellers, collect)
  expect(collect).not.toHaveBeenCalled()
  expect(selected.patch.seller_allowlist).toEqual(['one'])
  collect.mockResolvedValue({ patch: selected.patch, reply: 'Budget updated.' })
  const edited = await collectWithStores('budget 80', selected.patch, sellers, collect)
  expect(edited.patch.seller_allowlist).toEqual(['one'])
})

test('failed and refused mixed messages do not partially update store selection', async () => {
  const draft = { seller_allowlist: ['two'] }
  const collect = vi.fn().mockRejectedValue(new Error('unavailable'))
  await expect(collectWithStores('one dress and only from Relay Clothing', draft, sellers, collect)).rejects.toThrow('unavailable')
  expect(draft.seller_allowlist).toEqual(['two'])
  collect.mockResolvedValue({ patch: { ...draft, collection: { status: 'out_of_scope' } }, reply: 'Unsupported.' })
  const result = await collectWithStores('a book and only from Relay Clothing', draft, sellers, collect)
  expect(result.patch.seller_allowlist).toEqual(['two'])
  expect(result.reply).not.toContain('now set')
})

test('an explicit any-store choice can replace a restriction without inventing a clothing purchase', async () => {
  const draft = { seller_allowlist: ['one'], soft: [], collection: { status: 'out_of_scope' } }
  const collect = vi.fn()
  const result = await collectWithStores('Any store', draft, sellers, collect)
  expect(result.patch.seller_allowlist).toBeNull()
  expect(result.patch.collection.status).toBe('out_of_scope')
  expect(result.reply).toContain('Any store')
  expect(collect).not.toHaveBeenCalled()
})

test.each(["that's from", 'that is from', 'which is from', 'that’s from'])('a positive relative store clause is also an allowed-store restriction: %s', (phrase) => {
  expect(storeSelection(`i want to buy a black dress ${phrase} relay clothing`, sellers))
    .toMatchObject({ message: 'i want to buy a black dress', seller_allowlist: ['one'] })
})

test.each(["that's not from Relay Clothing", "that's from Relay Clothing or Unknown Shop"])('negative or unknown relative store clauses do not grant permission: %s', (phrase) => {
  expect(storeSelection(`i want a dress ${phrase}`, sellers)).toBeNull()
})

test.each(sellers)('an ordinary from clause selects the catalog store $name', (seller) => {
  for (const name of [seller.name, seller.name.toLowerCase()]) {
    expect(storeSelection(`i want to buy a black dress from ${name}`, sellers))
      .toMatchObject({ message: 'i want to buy a black dress', seller_allowlist: [seller.seller_id] })
    expect(storeSelection(`from ${name}`, sellers))
      .toMatchObject({ message: '', seller_allowlist: [seller.seller_id] })
  }
})

test('plain from can name multiple allowed stores without silently broadening to any store', () => {
  expect(storeSelection('one dress from Relay Clothing or Studio Basics', sellers))
    .toMatchObject({ message: 'one dress', seller_allowlist: ['one', 'two'] })
})

test.each([
  'i want a dress not from Relay Clothing', "i don't want a dress from Relay Clothing",
  'if i buy a dress from Relay Clothing', 'maybe a dress from Relay Clothing',
  'a dress from Unknown Shop', 'one dress from Relay Clothing or Unknown Shop',
  'one dress from Unknown Shop or Relay Clothing', 'one dress from Relay Clothing Outlet',
])('negative, tentative and unknown from clauses cannot change permission: %s', (message) => {
  expect(storeSelection(message, sellers)).toBeNull()
})

test('the screenshot conversation selects Relay Clothing on the first turn and retains it on the next', async () => {
  const draft = { seller_allowlist: null, soft: [], collection: { status: 'needs_input' } }
  const collect = vi.fn(async (message, current) => ({ patch: { ...current }, reply: 'Requirements updated.' }))
  const first = await collectWithStores('i want to buy a black dress from Relay Clothing', draft, sellers, collect)
  expect(collect).toHaveBeenLastCalledWith('i want to buy a black dress', draft)
  expect(first.patch.seller_allowlist).toEqual(['one'])
  expect(first.patch.soft).toEqual([])
  expect(first.reply).toContain('Allowed stores is now set to Relay Clothing')
  const second = await collectWithStores('i want it to be m and one is enough and budget is 70', first.patch, sellers, collect)
  expect(second.patch.seller_allowlist).toEqual(['one'])
})
