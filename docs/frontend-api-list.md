# 前端 API 精簡清單

前端交接入口，依 [contracts 第 5 節](contracts.md#5-endpoints) 整理（2026-10-29）。
**所有端點均列為待完成／待串接需求；本文件不記錄後端實作完成狀態。**
正式格式及決策以 [contracts](contracts.md)／[decisions](decisions.md) 為準；補充解釋見 [詳細需求](frontend-api-requirements.md)。
舊 email 清單與平面 `{hard, soft}` 傳輸提案作廢，不再維護另一套 API。

開發環境由 Vite `/api` 代理 Core。除 `/health`、Stripe webhook 外，均帶 `X-Demo-User: <user_id>`；不在 body 傳 user ID。
GET 輸入為 query，POST／PATCH 為 JSON；`—` 為不需 body。金額均為 SGD 整數分。

## 商品與商店：待完成／待串接

| 方法與 URL | 輸入 | 輸出 |
|---|---|---|
| `GET /catalog/search` | `q?, category?, color?, size?, max_price?`；單色、單價上限 | `{products: Product[]}`；最多 20 個，僅含符合條件且有庫存的 variants |
| `GET /catalog/products/{id}` | product ID | `Product`；所有有庫存的 variants，無庫存時 `[]` |
| `GET /catalog/sellers` | — | `{sellers: [{seller_id, name}]}` |
| `GET /catalog/options` | — | `{categories, colors, sizes}`；與 Core 驗證使用同一詞彙 |

Product 沒有 seller_name；前端以 seller_id 對照 sellers。完整欄位見 contracts 的 Product shape。

## 授權與代理：待完成／待串接

**一次只買一種商品，傳輸仍是 slots 陣列，長度固定為 1。**
Core 模式分開保留及編輯每件上限 `slots[0].hard.max_price` 與總預算 `max_total`；任一項可為 `null`，不互相推算或覆寫。解析、追問與儲存都保留兩項限制；簽署前由 Core 檢查消費上限。沒有多商品編輯畫面。

| 方法與 URL | 輸入 | 輸出 |
|---|---|---|
| `POST /intents/parse` | `{raw_request, current: {slots, max_total} 或 null}` | 完整 `{slots, max_total, reply}`；不儲存資料 |
| `POST /intents/collect` | `{raw_request, current: ChatDraft 或 null, confirmed_fields: string[], pending_switch: boolean}` | `{draft: ChatDraft, status, confirmed_fields, missing_fields, reply}`；不包在 collection 內、不儲存資料 |
| `POST /intents` | `{raw_request, mode}` | `201 MandateView`，DRAFT |
| `PATCH /intents/{id}` | `{slots?, max_total?, seller_allowlist?, expires_at?}` | `MandateView`；僅 DRAFT 可改 |
| `GET /intents` | — | `MandateView[]`，自己的授權，新到舊；含 expired／watching，沒有 cart／verdict／log |
| `GET /intents/{id}` | intent ID | `IntentDetail`，包裝見下方 |
| `POST /intents/{id}/register` | — | `RequestOptions`，移至 REGISTERED |
| `POST /intents/{id}/sign` | `Assertion` | APPROVED 的 `MandateView` |
| `POST /intents/{id}/run` | —；**不帶冪等 key** | `202 {intent_id, run_id}`；已有執行中工作時 409 run_in_progress |
| `GET /intents/{id}/events` | fetch 加身分 header；重連帶 `Last-Event-ID` | SSE；事件格式以 contracts 為準 |
| `POST /intents/{id}/approve-cart` | `Assertion`；header `Idempotency-Key` | `{intent_id, status: "FULFILLING", order_id}`；fail 不可批准，exception 可批准 |
| `POST /intents/{id}/revoke` | — | `MandateView`；已過期時成功回 EXPIRED |

IntentDetail：`{mandate, latest_cart, verdict, log, latest_run, run_events, order_id, signing_options, cart_approval_options}`。
兩個 options 欄位由 Core 重建；前端重新整理後可接續簽署。過期時均為 null。
不用額外 `/approve-cart/options` 端點，也不傳舊版的 challenge_id 包裝。

聊天使用 `/intents/collect`。ChatDraft 與 `{slots, max_total}` 相同，但 `qty` 可為 `null` 表示未回答；尺寸只接受單一值或明確 Any，不傳 `size_allowlist`。`status` 為 `needs_input`／`ready`／`out_of_scope`／`confirm_switch`，不是授權狀態。confirmed_fields／pending_switch 可省略，預設為 `[]`／`false`。

## 訂單與錢包：待完成／待串接

| 方法與 URL | 輸入 | 輸出 |
|---|---|---|
| `GET /orders` | — | `{orders: OrderView[]}`，自己的訂單，新到舊、無分頁 |
| `GET /orders/{id}` | order ID | `OrderView` 加 verdict／log |
| `POST /orders/{id}/ship` | — | 更新的 `OrderView` |
| `POST /orders/{id}/deliver` | `{matches: boolean}` | 更新的 `OrderView`；釋放或退款 |
| `GET /wallet` | — | `{balance, escrow_held, entries}` |
| `POST /wallet/demo-funds` | `{amount}`，1–100000；header `Idempotency-Key` | 更新的 wallet；Core 模式也可用，不經 Stripe |
| `POST /wallet/topup` | `{amount}`，至少 1 | `{client_secret}`；由驗簽 webhook 入帳 |
| `POST /demo/variants/{variant_id}/price` | `{price}`，1–1000000 | `{variant_id, product_id, previous_price, price, runs_started: [{intent_id, run_id}]}`；示範降價觸發重新執行 |

OrderView 使用已購買的 `items` snapshot，含 seller_id／seller_name；前端從 items[0] 轉成單商品畫面所需資料。
Wallet entries 含 `kind`／`order_id`，不靠正負號猜加值或退款。
每次獨立批准／示範加值使用新 key，同一次動作的重試沿用原 key。

## 示範身分與 Passkey：待完成／待串接

| 方法與 URL | 輸入 | 輸出 |
|---|---|---|
| `POST /passkeys/register/begin` | — | WebAuthn CreationOptions |
| `POST /passkeys/register/finish` | Browser RegistrationCredential | `201 {credential_id, created_at}`；並行註冊可能 409 already_enrolled |
| `GET /passkeys` | — | `[{credential_id, transports, created_at}]` |
| `GET /health` | —；不需身分 header | `200 {status: "ok", database: "reachable"}`，或 DB 不可用的 503 |

示範使用者保留在 VITE_DEMO_USERS_JSON：usr_01 Alex、usr_02 Sam、usr_03 Jamie。
不新增 `/demo/users`、`/auth/me`、login/signup/logout 或 demo-session 路由。

Assertion：`{credential_id, authenticator_data, client_data_json, signature}`，binary 使用 base64url。
RequestOptions：`{challenge, rpId, allowCredentials, userVerification: "required", timeout}`。
Passkey enrolment 與 mandate register 是不同操作，完整 browser credential 欄位以 contracts 為準。

## 共同狀態與錯誤

- expired／watching 由 Core 計算，前端顯示，不自行改狀態。watching 也可能來自 blocked 的 run。
- latest_run 提供 state／outcome／reason；不用 mock 的 run_note 作 Core 協定。
- SSE：run.started、agent.step、check.done、run.completed、run.failed。watching 期間維持連線；斷線只重讀／重連，不重送 run 或 checkout。
- Core 拒絕：`{detail: {reasons: [...], field?, allowed?, value?}}`；FastAPI 驗證的 detail 是陣列。
- unknown_value／parse_invalid 應提示要修改的欄位和值；already_enrolled 後重新取得 passkey 狀態。

## 後端配套：待完成（非前端直呼）

`POST /webhooks/stripe` 接收 Stripe event 與 Stripe-Signature，驗簽、去重後入帳。
前端不直接呼叫 LLM `/parse`、`/agent/step`、`/judge`，不需要獨立 `/checkout`。
