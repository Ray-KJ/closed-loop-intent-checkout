export const API_MODE = import.meta.env.VITE_API_MODE || 'demo'
if (!['demo', 'core'].includes(API_MODE)) throw new Error('VITE_API_MODE must be demo or core.')
export const isCoreMode = API_MODE === 'core'
export const CORE_BASE = (import.meta.env.VITE_CORE_API_BASE || '/api').replace(/\/$/, '')
// One product remains the UI scope. The team must confirm its final wire schema.
export const CORE_INTENT_SCHEMA = import.meta.env.VITE_CORE_INTENT_SCHEMA || 'single'
if (!['single', 'slots'].includes(CORE_INTENT_SCHEMA)) throw new Error('VITE_CORE_INTENT_SCHEMA must be single or slots.')
