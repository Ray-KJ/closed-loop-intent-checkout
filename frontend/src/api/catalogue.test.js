import { afterEach, beforeEach, expect, test, vi } from 'vitest'

let api, request
beforeEach(async () => {
  vi.resetModules()
  const storage = new Map()
  vi.stubGlobal('localStorage', {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
  })
  api = await import('./index')
  ;({ request } = await import('./store'))
})
afterEach(() => vi.unstubAllGlobals())

test('search displays all three store names, hides stock and excludes sold-out variants', async () => {
  const { products } = await api.getProducts()
  expect(new Set(products.map((item) => item.seller_name))).toEqual(new Set(['Everyday Apparel', 'Studio Basics', 'Relay Clothing']))
  expect(products.some((item) => item.product_id === 'prd_0301003')).toBe(false)
  expect(products.every((item) => item.variants.every((variant) => !('stock' in variant)))).toBe(true)
})

test('keyword search is case-insensitive and matches every word across name and description', async () => {
  const { products } = await api.getProducts({ q: '  COTTON relaxed ', category: 'Trousers', color: 'Dark Blue', size: 'M', max_price: 4800 })
  expect(products.map((item) => item.product_id)).toEqual(['prd_0108777', 'prd_0401001'])
})

test('color, size and price must all match the same in-stock variant', async () => {
  await request((state) => { state.products = [{ product_id: 'cross', prod_name: 'Test', category: 'T-shirt', seller_id: 'sel_01', detail_desc: '', variants: [
    { variant_id: 'a', color: 'Black', size: 'S', price: 1000, stock: 1 },
    { variant_id: 'b', color: 'White', size: 'M', price: 1000, stock: 1 },
    { variant_id: 'c', color: 'Black', size: 'M', price: 1000, stock: 0 },
    { variant_id: 'd', color: 'Black', size: 'M', price: 3000, stock: 1 },
  ] }] })
  expect((await api.getProducts({ color: 'Black', size: 'M', max_price: 2000 })).products).toEqual([])
  expect((await api.getProducts({ color: 'Black', size: 'M', max_price: 3000 })).products[0].variants.map((item) => item.variant_id)).toEqual(['d'])
})

test.each([
  [{ max_price: -1 }, 'non-negative integer'],
  [{ max_price: 1.5 }, 'non-negative integer'],
  [{ category: 'Shoes' }, 'supported clothing category'],
  [{ color: 'Purple' }, 'Unknown color'],
  [{ unsupported: true }, 'Unsupported search parameter'],
])('rejects unsupported filters and invalid prices', async (filters, message) => {
  await expect(api.getProducts(filters)).rejects.toThrow(message)
})

test('returns sorted results capped at twenty and sorted matching variants', async () => {
  await request((state) => { state.products = Array.from({ length: 25 }, (_, i) => ({ product_id: `test_${String(25 - i).padStart(2, '0')}`, prod_name: 'Test', category: 'T-shirt', seller_id: 'sel_01', detail_desc: '', variants: [
    { variant_id: 'z', color: 'Black', size: 'M', price: 1000, stock: 1 },
    { variant_id: 'a', color: 'Black', size: 'S', price: 1000, stock: 1 },
  ] })) })
  const { products } = await api.getProducts()
  expect(products).toHaveLength(20)
  expect(products[0].product_id).toBe('test_01')
  expect(products.at(-1).product_id).toBe('test_20')
  expect(products[0].variants.map((item) => item.variant_id)).toEqual(['a', 'z'])
})

test('product details retain variant IDs and seller name without mutating stored records', async () => {
  const product = await api.getProduct('prd_0108775')
  expect(product.seller_name).toBe('Relay Clothing')
  expect(product.variants.map((item) => item.variant_id)).toContain('var_0108775015_M')
  product.prod_name = 'Changed'
  expect((await api.getProduct(product.product_id)).prod_name).toBe('Cotton joggers')
  await expect(api.getProduct('missing')).rejects.toThrow('Product not found')
})

test('filter options expose supported categories and unique colors and the shared XS–XL sizes', async () => {
  const options = await api.getCatalogueOptions()
  expect(options).toEqual({ categories: ['Trousers', 'T-shirt', 'Dress'], colors: ['Black', 'Dark Blue', 'White'], sizes: ['XS', 'S', 'M', 'L', 'XL'] })
})
