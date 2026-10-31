import { expect, test } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { ProductOptions } from './ProductOptions'

test('large variant sets use a compact summary and grouped expandable details', () => {
  const variants = ['Black', 'White', 'Dark Blue', 'Green', 'Pink', 'Red', 'Beige', 'Grey'].flatMap((color) => ['L', 'M', 'S', 'XL', 'XS'].map((size) => ({ color, size })))
  const html = renderToStaticMarkup(<ProductOptions variants={variants} />)
  expect(html).toContain('8 colors · Sizes: XS, S, M, L, XL')
  expect(html).toContain('<details>')
  expect(html).toContain('View matching colors and sizes')
  expect(html.match(/<li>/g)).toHaveLength(8)
  expect(html).not.toContain('Black / L · Black / M')
})

test('details retain the sizes for each returned color without inventing combinations', () => {
  const html = renderToStaticMarkup(<ProductOptions variants={[{ color: 'Black', size: 'S' }, { color: 'White', size: 'M' }, { color: 'Black', size: 'S' }]} />)
  expect(html).toContain('2 colors · Sizes: S, M')
  expect(html).toContain('<strong>Black</strong><span>S</span>')
  expect(html).toContain('<strong>White</strong><span>M</span>')
  expect(html.match(/<li>/g)).toHaveLength(2)
})

test('a filtered single color has a singular label and only returned sizes', () => {
  const html = renderToStaticMarkup(<ProductOptions variants={[{ color: 'Dark Blue', size: 'M' }]} />)
  expect(html).toContain('1 color · Sizes: M')
  expect(html).not.toContain('XS, S')
})
