const escapePattern = (value) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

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
