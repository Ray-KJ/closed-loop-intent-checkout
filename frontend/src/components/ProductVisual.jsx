import { useState } from 'react'

export function ProductVisual({ product, variant, small = false }) {
  const source = variant?.image_url || (!variant ? product.variants?.[0]?.image_url : null) || product.image_url
  const safeSource = typeof source === 'string' && /^(https?:\/\/|\/(?!\/))/.test(source) ? source : null
  const [failedSource, setFailedSource] = useState(null)
  const category = product.category
  const shapes = {
    Trousers: <><path d="M48 28h64l-4 49 10 53H86L80 83l-6 47H42l10-53-4-49Z" /><path d="M48 42h64M80 42v41M60 45l-5 18m45-18 5 18" /></>,
    'T-shirt': <><path d="m55 32-30 20 15 25 15-9v60h50V68l15 9 15-25-30-20c-5 15-45 15-50 0Z" /><path d="M64 35c0 18 32 18 32 0M55 111h50" /></>,
    Dress: <><path d="M57 25h15c0 13 16 13 16 0h15l9 35-18 9 22 60H44l22-60-18-9 9-35Z" /><path d="M66 69h28M70 81l-9 37m29-37 9 37" /></>,
  }
  if (safeSource && failedSource !== safeSource) return <div className={`product-visual product-photo ${small ? 'small' : ''}`}><img src={safeSource} alt={`${product.prod_name}${variant?.color ? ` · ${variant.color}` : ''}`} loading="lazy" onError={() => setFailedSource(safeSource)} /></div>
  return <div className={`product-visual ${category === 'Dress' ? 'sage' : category === 'T-shirt' ? 'sand' : 'blue'} ${small ? 'small' : ''}`} aria-label={`${product.prod_name} illustration; product photo unavailable`} role="img">
    <svg viewBox="0 0 160 160" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{shapes[category] || shapes.Trousers}</svg>
    {!small && <span className="visual-caption">Product photo unavailable</span>}
  </div>
}
