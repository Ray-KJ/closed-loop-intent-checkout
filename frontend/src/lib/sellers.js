export const sellerName = (id, sellers = []) => sellers.find((seller) => seller.seller_id === id)?.name || id
export const allowedStoreNames = (ids, sellers = []) => ids === null ? 'Any store' : ids.map((id) => sellerName(id, sellers)).join(', ')
