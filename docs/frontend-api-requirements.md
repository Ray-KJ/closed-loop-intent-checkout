# 前端 API 詳細需求

依 main `b25690d` 的 [contracts](contracts.md)／[decisions](decisions.md) 更新，日期 2026-10-25。
這份文件解釋前端如何使用共同規格；[精簡清單](frontend-api-list.md) 是交接入口。
**所有端點統一保留為待完成／待串接需求，不在此宣告後端已完成。**
新增介面提案應寫入 contracts 的 PR 或標示的提案區，避免再維護平行格式。

## 單商品 UI，單項 slots 協定

單商品決定只限制前端一次送一項，不將共同格式改成平面的 hard／soft。
Core adapter 一律送 slots；舊 VITE_CORE_INTENT_SCHEMA=single 設定不再切換格式。
前端維持單商品及數量控制；Core 模式分開顯示及編輯每件上限與總預算，不新增多商品編輯器。

POST /intents 僅傳 raw_request／mode。Core 建立 DRAFT 後，PATCH 確認的完整單項條件及權限，例如：

```json
{
  "slots": [{
    "id": "slot1",
    "hard": {"category": "Trousers", "color": ["Dark Blue"], "size": "M", "max_price": 3500, "qty": 2},
    "soft": [{"id": "s1", "text": "cotton"}, {"id": "s2", "text": "relaxed fit"}]
  }],
  "max_total": 6000,
  "seller_allowlist": ["sel_03"],
  "expires_at": "2026-10-27T16:00:00Z"
}
```

UI total budget 映射至 max_total，每件上限映射至 slots[0].hard.max_price。兩者獨立保留（包括 null），不以每件上限乘數量補出總預算，也不在儲存時清除每件上限。
為相容既有 demo 資料，前端 view model 的 hard.max_price 仍表示總預算，另以 unit_max_price 保存 Core 的每件上限；unit_max_price 不是新 API 欄位，不直接傳給 Core。
Core 仍執行共同的數量、消費上限及狀態驗證。
草稿部分修改先讀現有 detail，再保留未改的欄位與 slot ID；不把 omitted 的 soft 清空。
舊 signed local records 不重寫，也不當成有效的 Core 簽章。

## 聊天與日期

聊天改用 POST /intents/collect，送平面 `{raw_request, current, confirmed_fields, pending_switch}`，
讀取未包裝的 `{draft, status, confirmed_fields, missing_fields, reply}`。Core 取得目錄選項後呼叫 LLM collect 模式。
回應必須是完整新草稿，不是 patch；可清空原來 soft 清單。LLM 必須保留使用者未修改的條件。
聊天 qty 可為 null；尺寸只有單一值或明確 Any。「S 或 M」需追問一個尺寸，不能自行選一個或當成 Any。
舊多尺寸草稿保留其他條件並要求重新選尺寸，不傳 size_allowlist。舊 POST /intents/parse 保持原格式供既有呼叫者使用。
建立授權時從目前已確認的條件重建自然語言，再 PATCH 精確欄位；對話紀錄和遭拒請求不放入購買摘要。
collect 的 404／405 才表示聊天尚不可用；422／503 保留實際錯誤意義，不切換到模擬回應。
對話及草稿儲存是 client 功能，不另增 server save-draft 路由。

日期只選日期，包含整個所選 Singapore 日期，到下一日 00:00 SGT 失效。
例如選 2026-10-20 → expires_at 2026-10-20T16:00:00Z。
POST 的預設到期是建立後 24 小時；使用者選擇由 PATCH 覆寫。
PATCH／register 的時間範圍是現在起 1 小時至 30 天，由 Core 再驗證；register 的 unbounded 也應顯示。
畫面只使用 Core 的 expired／watching，不用裝置時間猜付過款的授權已過期。

## 身分、簽署與批准

VITE_DEMO_USERS_JSON 與 Core seeded users 保持一致：Alex usr_01、Sam usr_02、Jamie usr_03。
所有 business request 帶 X-Demo-User，user_id 不在 body。這是示範切換器，passkey 用於簽署，不是登入。
其他使用者的 intent／order reads 回 404，wallet 僅目前身分；模擬器依共同規格開放給已選定使用者。

Passkey 流程：begin → browser credentials.create → finish → GET /passkeys。
若 begin 或 finish 回 already_enrolled，重新取得 Core credential 狀態，不偽造已註冊旗標。
Mandate register 後，signing_options 由 GET detail 重建；reload 不依賴記憶體快取的 challenge。
Browser credentials.get 產生 flat Assertion，再 POST /sign。cart approval 使用獨立的 cart_approval_options。
兩個 options 至多一個非 null，過期時均為 null。原生 browser/WebAuthn 的 user verification 由 Core options 指定。

fail 隱藏批准入口，adapter 與 mock 也拒絕；exception 顯示 Cannot tell，保留使用者批准選項。
批准動作綁定使用者正在看的 cart hash；若簽署前重新讀取的 cart 改變，先要求重新審查。
批准及 demo-funds 使用 Idempotency-Key：每次新動作新 UUID，同一次失敗重試沿用原 key。
不因 SSE 斷線重送付款或啟動執行。

## Intent detail、執行與等待降價

直接採 contracts 的 detail 包裝：mandate、latest_cart、verdict、log、latest_run、run_events、order_id、signing_options、cart_approval_options。
列表只讀 mandate views；選取後讀 detail。Core constraint ID 保留 slot 前綴，UI 對應該 slot 的 soft ID 和 hard 值。
max_total 顯示總預算證據，slot.hard.max_price 若出現則是單價證據；不混用標籤。

latest_run 的 state/outcome/reason 決定執行提示。running 期間停用再次 run／approve。
blocked 或 no_match 且 watching=true 顯示 Waiting for price drop，狀態仍是 APPROVED。
新的 price_drop run 使用同一份授權與簽署權限，前端不另送 run。

SSE 使用 fetch 加 X-Demo-User。保留 Last-Event-ID，依序接收五種共同事件。
run.completed 不直接關閉 watching 的訂閱；由 server 保持連線，或斷線後讀 detail 再決定重連。
重連採有限間隔退避；401／404 停止，切換使用者／頁面時 abort 並清除 timer，避免舊資料更新新畫面。
前端只讀取與更新畫面，不在連線失敗時重送 POST /run 或 /approve-cart。

Demo price control 呼叫 POST /demo/variants/{variant_id}/price，金額 1–1000000 分。
Core 回 runs_started（只含目前使用者）後重讀列表／detail；實際跨使用者觸發由 Core 負責。
本機 mock 可示範 no_match → watching → 陷阱被擋 → 真正符合商品降價後買入，仍是 deterministic fixture，不是 LLM。

## 商品、訂單與錢包映射

商品沒有 seller_name；前端用 seller_id join GET /catalog/sellers，不要求 Core Product 加同名欄位。
category／color／size 選項來自 GET /catalog/options，不以任意 UI 值代替 Core 詞彙。
產品圖片仍待資料匯入；order item.image_url 可為 null，顯示明確的圖片 unavailable fallback。

OrderView 的 seller_id／seller_name 及 items 是購買 snapshot。
Core adapter 取 items[0] 建立單商品 UI 的 product／variant／cart；不查現行商品來重建舊訂單。
order detail 的 verdict／log 直接保留；ship／deliver 回 order view，操作後再讀 detail 更新時間軸。
每項 category 與 image_url 用於圖像 fallback 與分類顯示，沒有額外要求 detail_desc snapshot。

Wallet 的 held total 名稱為 escrow_held。entries 保留 kind、order_id、ref、at，依 kind 標示 refund／hold／seed／credit，不能只靠金額正負號猜來源。
Add demo funds 在 Core 模式也顯示，單次 1–100000 分，使用 Core ledger；與 Stripe test top-up 分開。
Stripe 路徑取得 client_secret 後交 Payment Element；只有驗簽 webhook 入帳，前端只重讀餘額。

## 錯誤與目前驗證邊界

Core refusal 的 detail 是 object，reasons 為陣列；顯示所有理由並保留 field／allowed／value。
unknown_value 顯示不接受的值與選項；parse_invalid 顯示無效解析欄位（value=0 也不能遺失）。
FastAPI validation 的 detail 是 list，使用 loc／msg 顯示輸入錯誤。非 JSON 500 與網路失敗仍顯示可讀提示。
HTTP timeout 30 秒，長於目前 Core 的單次 LLM timeout；串流獨立使用 AbortController。

main 3b840e4 已有 intent create/parse/edit/register/sign/list/detail、passkey、catalog search、demo price 路由。
Wallet/order、catalog detail/sellers/options、run/events/approve/revoke 等路由及真正 orchestrator 仍需 Core 補齊。
因此目前以 contracts 格式的 HTTP fixtures 測試 adapter、重連與畫面；不得宣稱真實服務已端到端驗收。
Setup 的密碼與 ports 隔離見 [setup](setup.md)；LLM provider／parse/judge 實作與四個整合示範腳本，留給後續獨立工作。
