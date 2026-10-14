# 前端 API 精簡清單

**所有端點均列為待完成／待串接需求；本文件不記錄實作完成狀態。**
依據目前 [contracts](contracts.md) 與 [decisions](decisions.md)，詳細欄位與待討論項目見 [API 需求](frontend-api-requirements.md)。

Core：`http://localhost:8000`。Vite 代理：`/api`，例如 `/api/catalog/search`。
除 `/health` 與 Stripe webhook 外，請求附 `X-Demo-User: <user_id>`；`user_id` 不放 body。
GET 輸入為 query；`{id}` 為路徑參數；POST／PATCH 為 JSON body。`—` 表示無 body，`?` 表示可省略。

**2026-10-14 團隊更新：一份授權只買一種商品，保留目前總預算與數量設計。**
以下 contracts 表仍反映 repo 中的 slots 格式；不代表前端要增加多商品功能。
Core 必須確認新決定的 wire schema：單商品提案 `PATCH {hard?, soft?, seller_allowlist?, expires_at?}`，
或保留只有一個 slot 的包裝。前端預設採 single 提案，也提供單 slot adapter；兩者不可混用金額語意。

## Contracts 內的需求：全部待完成／待串接

`Mandate`、`Cart`、`Verdict` 直接採用 contracts 第 1–3 節。
未定義完整回應形狀的端點在下表明確標示，不能視為已定案。

| 方法與 URL | 輸入 | 輸出 |
|---|---|---|
| `GET /catalog/search` | `q?, category?, color?, size?, max_price?`；單色、單價分 | 商品與 variants；前端提案包裝 `{products: Product[]}` |
| `GET /catalog/products/{id}` | `product_id` | `Product`，含 variants 與商品文字 |
| `POST /intents` | `{raw_request, mode}` | `Mandate`，`DRAFT` |
| `PATCH /intents/{id}` | `{slots?, max_total?, seller_allowlist?, expires_at?}` | 儲存後的 `Mandate`；只允許 `DRAFT` |
| `GET /intents` | — | `(Mandate + expired)[]`，新到舊，無分頁，無 cart／verdict／log |
| `GET /intents/{id}` | `intent_id` | mandate（含 `expired`）、最新 cart、verdict、log；包裝待議 |
| `POST /intents/{id}/register` | — | WebAuthn `AssertionOptions`；狀態變成 `REGISTERED` |
| `POST /intents/{id}/sign` | `Assertion` | `Mandate`，`APPROVED` |
| `POST /intents/{id}/run` | — | 啟動執行；前端提案 `202 {run_id, intent_id}`，待議 |
| `GET /intents/{id}/events` | `intent_id`；重連方式待議 | SSE 進度；事件格式與身分傳遞方式待議 |
| `POST /intents/{id}/approve-cart` | `Assertion`；冪等 key（header 名稱待議） | 批准並 checkout；回應包裝待議，前端需 mandate／order ID |
| `POST /intents/{id}/revoke` | — | 更新的 mandate；已過期時 `200`、`EXPIRED` |
| `GET /wallet` | — | balance 與 ledger entries；前端額外需要 held escrow、currency，待議 |
| `POST /wallet/topup` | `{amount}`，整數分 | `{client_secret}`，供 Stripe 使用 |
| `GET /orders/{id}` | `order_id` | 訂單與 escrow；前端額外顯示欄位見詳細需求 |
| `POST /orders/{id}/ship` | — | 標記出貨；前端需更新的訂單，回應形狀待議 |
| `POST /orders/{id}/deliver` | `{matches: boolean}` | 釋放／退款；前端需更新的訂單，回應形狀待議 |
| `POST /passkeys/register/begin` | — | WebAuthn `CreationOptions` |
| `POST /passkeys/register/finish` | `RegistrationCredential` | `201 {credential_id, created_at}` |
| `GET /passkeys` | — | `[{credential_id, transports, created_at}]` |
| `GET /health` | —，不需身分 header | `200 {status: "ok", database: "reachable"}` 或 `503 {status: "error", database: "unreachable"}` |

`Assertion` = `{credential_id, authenticator_data, client_data_json, signature}`，binary 欄位以 base64url 傳遞。
`RegistrationCredential` = `{id, rawId, response: {clientDataJSON, attestationObject, transports}, type}`。
Passkey 註冊和 mandate 的 `/register` 是不同操作。

## 前端補充提案：全部待討論／待完成／待串接

這些 URL 尚未列入共同 contracts，須由團隊同意後實作。

| 方法與 URL | 輸入 | 輸出／用途 |
|---|---|---|
| `GET /catalog/sellers` | — | `{sellers: [{seller_id, name}]}`；允許商店選擇器 |
| `GET /catalog/options` | — | `{categories: string[], colors: string[], sizes: string[]}`；篩選選項，也可改用共用靜態清單 |
| `GET /orders` | — | `{orders: OrderView[]}`；目前使用者的訂單，新到舊；分頁待議 |
| `GET /demo/users` | —；初次取得身分清單的 header 規則待議 | `{users: [{user_id, name, email}]}`；也可由共用 seeded-user 設定取代此 API |
| `POST /intents/parse` | `{raw_request, current: {slots, max_total}}` | `{slots, max_total, reply}`；若保留多輪對話，用 Core 呼叫 LLM；也可改為送完整請求到 `POST /intents`，取消此 API |

另須決定如何取得 cart approval 的 WebAuthn request options：可擴充 `GET /intents/{id}` 回應或新增 options 端點。**目前沒有已定案的 URL。**

## 後端配套需求（非前端直接呼叫）：待完成

| 方法與 URL | 輸入 | 輸出 |
|---|---|---|
| `POST /webhooks/stripe` | Stripe event、`Stripe-Signature` header | 驗簽及去重後確認接收；HTTP／body 形狀待議 |

前端不直接呼叫 LLM 的 `/parse`、`/agent/step`、`/judge`，也不需要獨立 `/checkout`。
本機「Add demo funds」、儲存草稿、登出是 mock／本機操作，不能直接當成共同 API。
