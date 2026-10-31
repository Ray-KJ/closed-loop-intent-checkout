const sizes = ['XS', 'S', 'M', 'L', 'XL']
const sortSizes = (values) => [...values].sort((a, b) => {
  const position = (value) => sizes.includes(value) ? sizes.indexOf(value) : sizes.length
  return position(a) - position(b) || a.localeCompare(b)
})

export function ProductOptions({ variants }) {
  const colors = new Map()
  const allSizes = new Set()
  for (const variant of variants) {
    if (!colors.has(variant.color)) colors.set(variant.color, new Set())
    colors.get(variant.color).add(variant.size)
    allSizes.add(variant.size)
  }
  return <div className="catalog-variant-options small muted">
    <p>{colors.size} color{colors.size === 1 ? '' : 's'} · Sizes: {sortSizes(allSizes).join(', ')}</p>
    <details>
      <summary>View matching colors and sizes</summary>
      <ul aria-label="Matching sizes by color">{[...colors].map(([color, options]) => <li key={color}><strong>{color}</strong><span>{sortSizes(options).join(', ')}</span></li>)}</ul>
    </details>
  </div>
}
