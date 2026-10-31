const escapePattern = (value) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** Resolve explicit positive store clauses against the loaded catalog, never model IDs. */
export function storeSelection(message, sellers = []) {
  const text = message.trim()
  const chinese = /[\u3400-\u9fff]/.test(text)
  if (/^(?:any (?:store|seller)(?: is fine)?|allow any (?:store|seller)|all (?:stores|sellers)|不限商店|不限店家)[.!。！]?$/i.test(text)) {
    return { message: '', seller_allowlist: null, reply: chinese ? '已在 Allowed stores 選擇不限商店。請在簽署前檢查。' : 'Allowed stores is now set to Any store. Check this choice before signing.' }
  }
  const known = sellers.filter((seller) => seller.seller_id && seller.name?.trim())
  if (!known.length) return null
  const names = known.map((seller) => escapePattern(seller.name.trim())).sort((a, b) => b.length - a.length)
  const stores = `(?:${names.join('|')})(?:\\s*(?:,|and|or|&|、|和|或)\\s*(?:${names.join('|')}))*`
  const restriction = `(?:only\\s+(?:(?:allow\\s+)?(?:(?:stores?|stroe|sellers?)\\s+)?(?:from|at)\\s+|(?:buy|shop)\\s+(?:from|at)\\s+|allow\\s+)|(?:buy|shop)\\s+only\\s+(?:from|at)\\s+|只(?:允許|允許從|從|在|要)\\s*)(${stores})(?:\\s+(?:購買|買))?`
  // Extract only a whole positive clause, at the start or end of a message.
  // Unknown names, exclusions and hypothetical/ambiguous instructions use guidance.
  const standalone = new RegExp(`^(?:${restriction}|(${stores})\\s+only)[.!。！]?$`, 'i').exec(text)
  const tail = !standalone && new RegExp(`(?:[,;，；]\\s*|\\s+and\\s+)${restriction}[.!。！]?$`, 'i').exec(text)
  const head = !standalone && !tail && new RegExp(`^${restriction}[,;，；]\\s*(.+)$`, 'i').exec(text)
  const source = !standalone && !tail && !head && new RegExp(`(?:^|\\s+)(?:(?:that(?:['’]s| is)|which is)\\s+)?from\\s+(${stores})[.!。！]?$`, 'i').exec(text)
  // A positive source names the requested store even without "only". Negation,
  // hypotheticals and alternatives about the purchase need clarification instead.
  if (source && /\b(?:not|never|avoid|exclude|except|without|if|unless|maybe|perhaps|rather than|instead of|don['’]t|doesn['’]t)\b/i.test(text.slice(0, source.index))) return null
  const matched = standalone || tail || head || source
  if (!matched) return null
  const selectedText = standalone ? matched[1] || matched[2] : matched[1]
  const selected = known.filter((seller) => new RegExp(`(?:^|[,\\s&、])${escapePattern(seller.name.trim())}(?=$|[,\\s&、])`, 'i').test(selectedText))
  if (!selected.length || new Set(known.map((seller) => seller.name.toLowerCase())).size !== known.length) return null
  const remainder = standalone ? '' : tail || source ? text.slice(0, matched.index).trim() : head[2].trim()
  return { message: remainder, seller_allowlist: selected.map((seller) => seller.seller_id),
    reply: chinese ? `已在 Allowed stores 選擇 ${selected.map((seller) => seller.name).join('、')}。請在簽署前檢查。` : `Allowed stores is now set to ${selected.map((seller) => seller.name).join(', ')}. Check this choice before signing.` }
}

export async function collectWithStores(message, draft, sellers, collect) {
  const selection = storeSelection(message, sellers)
  if (!selection) {
    const guidance = storeControlReply(message, sellers)
    return guidance ? { reply: guidance } : collect(message, draft)
  }
  const response = selection.message ? await collect(selection.message, draft) : { patch: draft, reply: '' }
  // Failed or refused clothing collection must not partially change permissions.
  if (!response?.patch || (selection.message && response.patch.collection?.status === 'out_of_scope')) return response
  return { ...response, patch: { ...response.patch, seller_allowlist: selection.seller_allowlist },
    reply: [response.reply, selection.reply].filter(Boolean).join(' ') }
}

/** A narrow UI shortcut for standalone store-control requests, never permissions. */
export function storeControlReply(message, sellers = []) {
  const text = message.trim()
  const names = [...new Set(sellers.map((seller) => seller.name?.trim()).filter(Boolean))]
    .sort((a, b) => b.length - a.length).map(escapePattern)
  const store = `(?:${names.join('|')})`
  const stores = `${store}(?:\\s*(?:,|and|or|&|、|和|或)\\s*${store})*`
  const english = names.length && new RegExp(`^(?:(?:please\\s+)?(?:(?:buy|shop)\\s+(?:only\\s+)?(?:from|at)\\s+|(?:use|choose|select|allow|avoid|exclude)\\s+(?:only\\s+)?|(?:only|not|no)\\s+|(?:stores?|sellers?)\\s*:\\s*))?${stores}(?:\\s+only)?[.!]?$`, 'i').test(text)
  const chinese = names.length && new RegExp(`^(?:請|请)?(?:只(?:要|選|选|用|允許|允许)|只?(?:從|从|在)|(?:商店|店家)(?:限定|選擇|选择)[:：]?)?\\s*${stores}\\s*(?:購買|购买|買|买|而已)?[。！!]?$`, 'i').test(text)
  const anyStore = /^(?:any (?:store|seller)|all (?:stores|sellers)|不限商店|不限店家|任何商店|所有商店)[.!。！]?$/i.test(text)
  if (!english && !chinese && !anyStore) return null
  return /[\u3400-\u9fff]/.test(text)
    ? '請在下方「Allowed stores」選擇允許的商店。聊天不會更改商店權限，目前選擇保持不變。'
    : 'Choose your allowed stores in the Allowed stores section below. Chat does not change store permissions; your current selection is unchanged.'
}
