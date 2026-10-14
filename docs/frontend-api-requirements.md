# 前端 API 詳細需求

這是後端交接需求，**所有端點均為待完成／待串接，不標示已實作**。
快速查看 URL／輸入／輸出請用 [精簡清單](frontend-api-list.md)。
共同規格以 [contracts](contracts.md) 與 [decisions](decisions.md) 為準；本文件標為「提案」的欄位／包裝不能直接變更共同規格。
目前前端是 React/Vite 網頁，`frontend/src/api/index.js` 可選 demo／core adapter；預設本機 demo，Core 模式不回退 mock。

## 請求規則

- 開發環境前端請求 `/api/...`，Vite 轉送 Core；WebAuthn 使用 `http://localhost:5173`，RP ID `localhost`。
- 每個 business request 帶 `X-Demo-User`，不在 body 傳 `user_id`。缺少或未知身分為 `401`。
- 別人的 intent（包括 SSE、sign、revoke 等所有 intent 路由）與 `GET /orders/{id}` 回 `404`。wallet 僅屬目前身分。
- `ship`／`deliver` 是示範模擬器，依 D37 可由任何已選定的 demo user 操作。
- 金額用 SGD 整數分。UTC 時間用 `YYYY-MM-DDTHH:MM:SSZ`。signed／hashed 數值須為 JavaScript safe integer。
- 空結果用空陣列；UI 需要 loading、empty、error 狀態。HTTP error body 的共同格式仍待議；須可取得 reason code、涉及欄位及允許值，而非只靠顯示文字判斷。
- `approve-cart` 支援冪等 key；提案 header `Idempotency-Key`。key 重試語意、失敗回應及 run 重複啟動行為須一起確認。

## 畫面與呼叫對應

| 畫面／行為 | 所需 API／資料 |
|---|---|
| Catalogue、商品 starting point | search、product detail；seller names、篩選選項與實際圖片 |
| Buy with agent、Review authorization | create intent → PATCH 編輯 → register → sign；多輪解析為額外提案 |
| Authorizations 清單 | `GET /intents`；展開才 `GET /intents/{id}`，不能假設清單含 cart／verdict／log |
| Agent steps、Every requirement | run、SSE、intent detail；每個 slot 的 cart 與 verdict、Core 記錄的 rejection／log |
| Confirm before paying | 取得 cart assertion options → browser passkey → approve-cart |
| Settings | seeded-user 清單或共用設定；passkeys list、register/begin、register/finish |
| Wallet | balance、held escrow、entries；topup → Stripe，不能把取得 client secret 視為已入帳 |
| Orders、Order detail | orders list 提案、order detail、ship、deliver；歷史購買 snapshot 與 log |

## Mandate：團隊已決定單一商品

2026-10-14 更新：不增加多商品授權，也不改目前總預算／數量控制。
共同 contracts 與 core/mandates 尚保留 slots；下方為該版本的 wire schema，**不是多商品 UI 的工作要求**。
前端預設提案 PATCH `{hard, soft, seller_allowlist, expires_at}`，hard.max_price 仍為整筆總預算。
Core 需確認是否採該單商品格式；也可設定前端 slots adapter，僅送 slot1，將總預算映射至 max_total。
兩種模式仍只買一種商品，不能把總預算誤當單價；共同文件及 Core functions 須由負責人同步。

### 既有 contracts wire 格式（供單 slot adapter）

`POST /intents` 僅傳 `{raw_request, mode}`。Core 呼叫 `/parse`，產生 DRAFT，設定 user ID 與預設到期時間。
接著以 `PATCH /intents/{id}` 儲存使用者確認的條件、商店與日期，例如：

```json
{
  "slots": [
    {
      "id": "slot1",
      "hard": {"category": "Trousers", "color": ["Dark Blue"], "size": "M", "max_price": null, "qty": 1},
      "soft": [{"id": "s1", "text": "cotton"}, {"id": "s2", "text": "relaxed fit"}]
    }
  ],
  "max_total": 6000,
  "seller_allowlist": ["sel_03"],
  "expires_at": "2026-10-20T16:00:00Z"
}
```

- `slots` 為 1–3 個，每個有獨立 hard／soft；`qty` 必填且至少 1。所有 cart items 必須同一 seller，每個 slot 恰好一項。
- `hard.max_price` 是**單價**，`max_total` 是**整個 cart 總額**。register 時必須有總額上限或每個 slot 都有單價上限，否則 `unbounded`。
- color 為明確顏色的非空陣列或 `null`，size 為 `XS/S/M/L/XL` 或 `null`；其他無限制的 hard 欄位可 `null`。
- `seller_allowlist` 為 `null`（任意商店）或非空 seller ID 清單；`[]` 回 `422`。Core 排序、去重 color 與 seller 集合；slots、soft、cart items 保留規格指定的順序。
- 過渡整合目前 UI 時，將 flat hard／soft 包成 `slot1`，color 字串包成陣列；舊 UI 的 Total budget 放 `max_total`，**不能直接放單價欄位**。不增加多商品編輯與顯示；拒絕多於一個 slot 的回應。
- 目前 starting point 是偏好而非 signed SKU 約束。共同 POST／PATCH 沒有 `reference_product_id`；若保留代理偏好需另議，不把它偷加進 signed payload。

## 日期：保留日期選擇器

使用者只選日期，權限包含整個所選的 Singapore 日期，於下一日 00:00 SGT 到期。
例如選 `2026-10-20` → `2026-10-21T00:00:00+08:00` → `2026-10-20T16:00:00Z`。
不需要新增時間選擇器。

Core 的 POST 預設是建立後 24 小時；自選日期必須透過 PATCH 覆寫。
PATCH 及 register 都檢查 `now + 1h <= expires_at <= now + 30d`，分別可能回 `expires_too_soon`／`expires_too_late`。
前端須限制可選日期、顯示 Core 錯誤；接近午夜的今天可能不合法，最遠日期也不能超過完整 30 天。
草稿放久後須在 Confirm brief 再驗證；不能只在選日期時檢查。
列表與詳情顯示 Core 回傳的唯讀 `expired`，不自行改 stored status 或比較時間判定付款後的訂單過期。

## Passkey 與 cart approval

Passkey enrolment：begin → 將 JSON binary 欄位解成 ArrayBuffer → `navigator.credentials.create` → finish。
begin challenge 為 Core 產生的隨機 32 bytes，單次使用、5 分鐘有效；每位 demo user 一次 enrolment。
finish 傳 browser registration JSON，成功後重新讀 `GET /passkeys`。不傳 private key，也不把 `hasPasskey: true` 當成註冊。

Mandate：`/intents/{id}/register` 回 assertion options，狀態變成 REGISTERED；用 `navigator.credentials.get` 後，把 browser response 轉成共同 flat `Assertion` 傳 `/sign`。
challenge 是最新 signed fields 的 raw SHA-256 digest（base64url），不是 `sha256:<hex>` 文字。Core 的 payload、驗簽與 user verification 是依據。

Confirm cart：另一個 assertion 綁定 exact cart hash，傳 `/approve-cart`，批准與 checkout 由 Core 完成。
**待議：** 如何取得 Core 對最新 cart 的 request options。提案在 intent detail 加 `cart_approval_options`，或新增 options endpoint；URL／失效與重試規則尚未定案。
`GET /passkeys` 可提供 allowCredentials，但不能由前端自己宣告任意 challenge 已被 Core 授權。

## Cart、證據及 SSE

Cart 採 contracts 第 2 節：每項含 `slot, variant_id, product_id, qty, unit_price`；Core 決定 seller、價格及總額。
Verdict 採第 3 節：constraint 名稱如 `slot1.hard.size`、`slot1.soft.s2`、`max_total`；qty mismatch 為 pick rejection，沒有 qty verdict row。
每個 item 顯示名稱、圖、variant、商店、數量、單價，並依 slot 顯示實際值或 exact quote／source field。
歷史證據應搭配當時的 listing snapshot，不能以更新後的商品文字解釋舊 verdict。

Intent detail 回應**提案**：`{mandate, latest_cart, verdict, log, run_events, order_id, product_snapshots}`；mandate 含 expired。
共同規格只要求 mandate／cart／verdict／log；其餘欄位、null 規則與包裝須與 Core 確認，不照搬目前 mock 的 flat object。

SSE **待議**：event 名稱、event ID、run ID、payload、完成／失敗事件與重連補送。
UI 需要搜尋結果、pick rejection、check verdict、最新狀態與 order ID；12 步上限由 Core 執行，拒絕的提案也計一步。
原生 `EventSource` 無法加 `X-Demo-User`；提案用帶 header 的 fetch stream，或共同決定替代身分傳遞方式，同時保留 ownership 檢查。
斷線後以 GET detail 恢復已儲存狀態，不能把斷線當成付款失敗而重複 checkout。

## 商品、訂單、錢包顯示資料

Product **前端需求提案**：`{product_id, prod_name, category, seller_id, seller_name, detail_desc, image_url, variants}`。
Variant：`{variant_id, color, size, price, image_url?}`；公開 stock／availability 欄位待議，Core 始終驗證真實庫存。
search 採共同五個 query 參數，color 為單色、max_price 為單價分；`{products: [...]}` 包裝與搜尋排序／上限須確認。
Seller picker 需 `{seller_id, name}`；由 product seller ID join sellers，避免名稱代替 ID 做權限判斷。
資料清理交付與必備圖片見 [商品資料需求](product-data-requirements.md)。

Order 採 contracts 第 6 節的 ID、intent ID、cart hash、amount、escrow、shipped／delivered timestamps。
OrderView **單商品畫面額外提案**：`created_at, status, mode, cart, verdict, log, item_snapshots`；需 product／variant snapshot、product name／description／image、seller name、color、size、原始單價；與目前 UI 欄位對照後定案。
即使商品刪除或改價也能顯示歷史購買；列表只回目前使用者的訂單，新到舊，供 All／In progress／Resolved 篩選。
ship／deliver 成功後回更新的 OrderView 或讓 UI 重讀 detail，回應方式待議。

Wallet **回應提案**：`{balance, escrow, currency: "SGD", entries: [{entry_id, account, amount, ref, at}]}`，entries 新到舊；escrow 為目前使用者尚 HELD 的總額。
ledger 金額帶正負號，餘額由 Core 計算，前端不可寫帳本。Orders、wallet 及 mandate 於成功 checkout／release／refund 後重讀。
topup 傳正整數 amount，取得 client secret 後交 Stripe；驗簽 webhook 才能入帳，前端 success 畫面不能自行加錢。
目前的 seeded wallet 與 Add demo funds 只屬本機示範，不新增未獲同意的 `/wallet/demo-funds`。

## 前端已準備的串接介面（需求仍待後端驗收）

HTTP adapter 傳 X-Demo-User、JSON body、顯示 Core reason／HTTP 錯誤，15 秒請求 timeout。
WebAuthn adapter 已實作 binary/base64url 轉換、browser create/get 與 flat Assertion，不產生假 credential。
SSE 使用 fetch，帶 header；收到事件或斷線後重讀 detail，沒有自動重送 run／checkout。
註冊後 reload 的簽署 options 提案欄位為 `signing_options`；cart approval 提案欄位為 `cart_approval_options`。
Stripe 模式使用 Payment Element、test publishable key 與 confirmPayment，成功後重讀 wallet，不自行入帳。
圖片元件可讀 product／variant image_url；真實圖片尚未交付。
core/payment、core/mandates 目前是 library functions，不能直接從前端 HTTP 呼叫；沒有自動合併它們。

## 還需要團隊決定

補充 URL、detail／order／wallet 包裝、照片欄位、cart assertion options、SSE auth 與重連、統一 error body、run／approval 冪等規則。
Confirm 模式批准 `fail` 的完成狀態須釐清：本次 mock 已改為只有含 exception 的購買才記 COMPLETED_WITH_EXCEPTIONS；fail-only 的 explicit approval 是否允許仍需團隊確認。
UI 已改 seeded-user switcher；Core 模式多輪聊天使用補充 parse 提案，路由尚未提供。
本需求不新增真實帳密 login/signup，也不將 Core→LLM 的三個端點曝露為前端直呼。
