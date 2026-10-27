export const API_MODE = import.meta.env.VITE_API_MODE || 'demo'
if (!['demo', 'core'].includes(API_MODE)) throw new Error('VITE_API_MODE must be demo or core.')
export const isCoreMode = API_MODE === 'core'
export const isCollectionPreview = isCoreMode && import.meta.env.VITE_COLLECTION_PREVIEW === '1'
export const CORE_BASE = (import.meta.env.VITE_CORE_API_BASE || '/api').replace(/\/$/, '')
// One product is one slot; the wire contract is not configurable.
export const CORE_INTENT_SCHEMA = 'slots'
