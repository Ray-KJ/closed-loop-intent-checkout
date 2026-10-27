// Limited LOCAL DEMO parser. Production language/color policy remains in LLM.
import { updateBrief, updateBriefSizes, hasSizePreview, applyCollectionResult, briefReadiness, missingLabel, wireBrief } from '../lib/brief'

export function collectDemoMessage(message, draft, options) {
  const chinese = /[\u3400-\u9fff]/.test(message)
  const category = /joggers?|trousers?|pants|長褲|长裤/i.test(message) ? 'Trousers'
    : /t-shirts?|\btees?\b|上衣|短袖/i.test(message) ? 'T-shirt' : /dress|洋裝|洋装|連衣裙|连衣裙/i.test(message) ? 'Dress' : null
  if (/\b(book|laptop|shoes?|jacket|phone)\b|買書|买书|一本書|一本书/i.test(message) && !category) {
    return applyCollectionResult(draft, { draft: { slots: [], max_total: null }, status: 'out_of_scope', confirmed_fields: [], missing_fields: [],
      reply: chinese ? '目前支援長褲、T-shirt 和洋裝。原本有效的購買條件已保留。' : 'We support trousers, T-shirts and dresses. Your previous brief is unchanged.' })
  }
  let next = draft
  const switching = category && draft.hard.category && category !== draft.hard.category && !/change|改成|改為|改为|keep|保留/i.test(message)
  if (category) next = updateBrief(next, 'category', category)
  if (switching) {
    next.collection.status = 'confirm_switch'; next.collection.pending_switch = true
    return { patch: next, reply: chinese ? '要保留先前的條件，還是重新開始？' : 'You are switching clothing categories. Keep the previous conditions or start fresh?' }
  }
  if (next.collection.status === 'out_of_scope') next = { ...next, collection: { ...next.collection, status: 'needs_input', missing_fields: [] } }
  const quantity = message.match(/\b(\d+)\s*(?:pairs?|items?|pieces?|tees?|t-shirts?|dresses|joggers?)\b|([一二兩两三四五六七八九]|\d+)\s*[件條条]/i)
  const wordQty = message.match(/\b(one|two|three|four|five)\b/i)
  if (quantity || wordQty) {
    const text = quantity?.[1] || quantity?.[2] || wordQty[1].toLowerCase()
    next = updateBrief(next, 'qty', ({ one: 1, two: 2, three: 3, four: 4, five: 5, 一: 1, 二: 2, 兩: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9 })[text] ?? Number(text))
  }
  if (/any colou?r|不限顏色|不限颜色|任何顏色|任何颜色/i.test(message)) next = updateBrief(next, 'color', null)
  else {
    let colors = options.colors.filter((color) => message.toLowerCase().includes(color.toLowerCase()))
    colors = colors.filter((color) => !colors.some((other) => other !== color && other.toLowerCase().includes(color.toLowerCase())))
    if (/navy|深藍|深蓝/i.test(message)) colors.push('Dark Blue')
    if (/dark.colou?rs?|深色/i.test(message)) colors = options.colors.filter((color) => color === 'Black' || color.startsWith('Dark '))
    if (/light.colou?rs?|淺色|浅色/i.test(message)) colors = options.colors.filter((color) => ['White', 'Off White'].includes(color) || color.startsWith('Light '))
    const excluded = options.colors.filter((color) => new RegExp(`(?:not|except|不要)\\s*${color}`, 'i').test(message))
    colors = [...new Set(colors)].filter((color) => options.colors.includes(color) && !excluded.includes(color))
    if (colors.length) next = updateBrief(next, 'color', colors)
    else if (/colou?r|顏色|颜色|\bgold\b/i.test(message)) next = updateBrief(next, 'color', null, { confirmed: false })
  }
  const alternatives = message.match(/\b(XS|XL|S|M|L)\s*(?:or|\/|或)\s*(XS|XL|S|M|L)\b/i)
  if (/any size|不限尺寸|任何尺寸/i.test(message)) next = updateBrief(next, 'size', null)
  else if (alternatives) next = updateBriefSizes(next, alternatives.slice(1).map((size) => size.toUpperCase()))
  else if (/\b(?:XS|S|M|L|XL)\s*(?:and|和)\s*(?:XS|S|M|L|XL)\b/i.test(message)) next = updateBrief(next, 'size', null, { confirmed: false })
  else {
    const size = message.match(/\bsize\s+(XS|XL|S|M|L)\b|\b(XS|XL|S|M|L)\s*號/i)
    if (size) next = updateBrief(next, 'size', (size[1] || size[2]).toUpperCase())
  }
  const money = [...message.matchAll(/(?:SGD\s*|\$|under\s+|budget\s+|預算\s*|预算\s*)(\d+(?:\.\d{1,2})?)([^,.;]*)/gi)]
  for (const amount of money) next = updateBrief(next, /each|per (?:item|unit)|每件|每條|每条/i.test(amount[2]) ? 'unit_max_price' : 'max_total', Math.round(Number(amount[1]) * 100))
  for (const text of ['cotton', 'linen', 'relaxed fit', 'slim fit', 'machine washable']) {
    if (message.toLowerCase().includes(text) && !next.soft.some((item) => item.text === text)) {
      next = { ...next, soft: [...next.soft, { id: `s_${crypto.randomUUID().slice(0, 8)}`, text: new RegExp(`(?:not|no)\\s+${text}`, 'i').test(message) ? `not ${text}` : text }] }
    }
  }
  const { ready, missing } = briefReadiness(next, options)
  const colors = next.hard.color?.join(', ')
  const colorNote = colors ? (chinese ? `建議顏色為 ${colors}，你可以檢查或修改。` : `Suggested colors: ${colors}. You can check or change this selection. `) : ''
  const sizeNote = hasSizePreview(next) ? (chinese ? `已記錄可接受尺寸 ${next.preview_sizes.join(' 或 ')}；你可以繼續補充需求並儲存草稿，多尺寸購買尚未開放簽署。` : `Accepted sizes: ${next.preview_sizes.join(' or ')}. You can keep chatting and save your brief; multi-size signing is not available yet. `) : ''
  const questions = missing.filter((path) => path !== 'size_support')
  const reply = ready
    ? colorNote + (chinese ? '條件已齊全，可以審閱並簽署授權，也可以繼續補充材質、版型或洗滌要求。' : 'Your brief is ready to review and sign. You can still add material, fit or care requirements.')
    : colorNote + sizeNote + (questions.length ? (chinese ? `請補充：${questions.map((path) => ({ category: '服裝類別', color: '顏色或不限顏色', size: '可接受的尺寸或不限尺寸', qty: '數量' })[path.split('.').at(-1)] || '預算').join('、')}。` : `Please provide ${questions.map(missingLabel).join(', ')}.`) : '')
  return applyCollectionResult(next, { draft: wireBrief(next, { collection: true }), status: ready ? 'ready' : 'needs_input', confirmed_fields: next.collection.confirmed_fields, missing_fields: missing, reply })
}
