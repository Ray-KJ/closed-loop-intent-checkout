import { expect, test } from 'vitest'
import { storeControlReply } from './storeGuidance'

const sellers = [{ seller_id: 'one', name: 'Relay Clothing' }, { seller_id: 'two', name: 'Studio Basics' }]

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
