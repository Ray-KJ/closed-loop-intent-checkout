import { expect, test } from 'vitest'
import { makeDraft } from '../mocks/agent'
import { collectDemoMessage } from './mock-collection'
import { briefReadiness, briefSummary, requireReadyBrief } from '../lib/brief'
const options = { categories: ['Trousers', 'T-shirt', 'Dress'], sizes: ['XS', 'S', 'M', 'L', 'XL'], colors: ['Black', 'White', 'Off White', 'Light Blue', 'Dark Blue'] }

test('local demo keeps light colors and total budget while asking for missing decisions', () => {
  const { patch, reply } = collectDemoMessage('I want light colors, SGD 50 total', makeDraft(), options)
  expect(patch.hard.color).toEqual(['Light Blue', 'Off White', 'White'])
  expect(patch.hard.max_price).toBe(5000)
  expect(patch.hard.qty).toBeNull()
  expect(briefReadiness(patch, options).ready).toBe(false)
  expect(reply).toContain('quantity')
})

test('book rejection does not enter the active request, and the next dress request starts supported collection', () => {
  const rejected = collectDemoMessage('I want to buy a book called Little Prince', makeDraft(), options)
  expect(rejected.patch.collection.status).toBe('out_of_scope')
  expect(briefSummary(rejected.patch)).toBe('')
  const dress = collectDemoMessage('I want to buy a dress', rejected.patch, options)
  expect(dress.patch.hard.category).toBe('Dress')
  expect(dress.patch.hard.qty).toBeNull()
  expect(briefSummary(dress.patch)).not.toMatch(/book|Prince|Update:/)
})

test('English and Chinese supported requests distinguish explicit any from missing decisions', () => {
  const english = collectDemoMessage('one dress, any color, any size, SGD 50 total', makeDraft(), options)
  const chinese = collectDemoMessage('一件洋裝，不限顏色，不限尺寸，總預算 SGD 50', makeDraft(), options)
  for (const value of [english, chinese]) expect(briefReadiness(value.patch, options).ready).toBe(true)
  expect(english.reply).toContain('review and sign')
  expect(chinese.reply).toContain('簽署')
})

test('size alternatives survive follow-ups without demanding one size or permitting purchase', () => {
  const first = collectDemoMessage('one black dress, size S or M, SGD 50 total', makeDraft(), options)
  expect(first.patch.preview_sizes).toEqual(['M', 'S'])
  expect(first.reply).toContain('Accepted sizes: M or S')
  expect(first.reply).not.toContain('Please provide')
  const edited = collectDemoMessage('SGD 40 total', first.patch, options)
  expect(edited.patch.preview_sizes).toEqual(['M', 'S'])
  expect(edited.patch.hard.max_price).toBe(4000)
  expect(() => requireReadyBrief(edited.patch)).toThrow('purchasing support')
  const single = collectDemoMessage('size M', edited.patch, options)
  expect(single.patch.preview_sizes).toBeUndefined()
  expect(briefReadiness(single.patch, options).ready).toBe(true)
})
