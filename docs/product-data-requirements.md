# 商品資料清理交付需求

供資料負責人、Core importer 與 frontend 共用。**圖片是必備交付，不是選填。**
目前 UI 用 SVG 服裝示意圖；收到圖片後仍須接上 image rendering。
共同資料映射請對照 [contracts](contracts.md) 與 [D18、D29](decisions.md)。

## 商品層級

| 欄位 | 要求／用途 |
|---|---|
| `product_id` | 唯一、穩定的字串 ID；保留來源 product code，API 使用 `prd_` 前綴 |
| `prod_name` | 商品名稱，商品卡片／訂單顯示 |
| `category` | 對應來源 `product_type_name`；目前只取 `Trousers`、`T-shirt`、`Dress` |
| `detail_desc` | 保留來源描述原文；LLM judge 的 quote 必須能在這段文字找到 |
| `image_url` 或 `image_path` | 實際圖片；URL 必須可存取，path 必須附圖片資料夾與對應關係 |
| `seller_id` | 所屬商店；來源沒有時由 generated layer 補，不猜真實商店 |

另交 sellers 表：`seller_id, name`。Core 可 join 出前端的 `seller_name`。
依共同規格每個商品屬一個 synthetic seller；每間商店都應有各 category，方便同店多商品 cart。

## Variant 層級

| 欄位 | 要求／用途 |
|---|---|
| `article_id` | 保留原始字串與前置零，用於文字／圖片／顏色追溯 |
| `variant_id` | 唯一 ID，API 使用 `var_<article_id>_<size>`；同商品不同顏色／尺寸分列 |
| `product_id` | 指向商品表；不可有找不到的外鍵 |
| `color` | 對應 `colour_group_name`，保持具體顏色與一致拼字 |
| `size` | `XS, S, M, L, XL`；來源沒有尺寸，由 generated layer 補 |
| `price` | SGD 整數分，例如 `4999`；來源沒有售價，由 generated layer 補 |
| `stock` | 非負整數；由 generated layer 補，Core 控制扣庫存 |
| `image_url` 或 `image_path` | 對應該顏色的圖片；同顏色不同尺寸可共用圖片 |

若商品預覽圖能涵蓋所有 variants，可共用該圖，但需標明哪些顏色沒有獨立圖片，避免顯示錯誤色款。
`index_group_name`（例如 `Divided`）、material／care 等其他文字欄位可額外交付；不是商店，也不是必要的 hard filter。
material／fit／care 不要把模型推論當成來源事實；原文與生成資料分開保存。

## 交付方式

- `products.csv`、`variants.csv`、`sellers.csv`，或相同結構的 JSON；UTF-8、ID 欄位以字串保存。
- `image_path` 使用相對路徑，附 `images/` 與 article／product 映射。Core importer 將它變成瀏覽器可取得的 image URL；不能直接回傳個人電腦絕對路徑。
- 附 source-to-field mapping、生成欄位清單、生成 seed／規則、缺圖與缺描述報告，讓每位組員可重建同樣資料。
- 驗收：ID 唯一、商品／商店外鍵有效、variant 顏色與圖片一致、圖片可讀、金額／庫存為合法整數、沒有遺失前置零。
- 資料集、圖片及原始 H&M 文字的取得／存放依 D18；不要為了交接把整份來源資料直接提交 Git。
- 陷阱商品另交 contracts 第 7 節的 generated edit／hash 與 case metadata；不在 trap file 複製整段來源文字。生成模型家族須與 judge 不同。
