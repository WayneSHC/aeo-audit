# Apify Store 上架資料

把 Actor 上到 Apify Store 要用的文案、定價和步驟。區塊裡的文字直接貼，其他是給自己看的說明。

這份文件有成本和停損的數字。要不要放進公開的 repo 由你決定，目前還沒 commit。

規則和數字是 2026-12-25 讀 Apify 官方文件查到的，之後可能會變：
[Publish your Actor](https://docs.apify.com/actors/publishing/publish.md)、
[Automated testing](https://docs.apify.com/actors/publishing/test.md)、
[Pay per event](https://docs.apify.com/actors/publishing/monetize/pay-per-event.md)、
[Actor pricing and costs](https://docs.apify.com/actors/monetize/pricing-and-costs.md)、
[Set up Actor monetization](https://docs.apify.com/actors/monetize/set-up-monetization.md)、
[Manage payouts](https://docs.apify.com/actors/monetize/monthly-payouts.md)、
[Store Publishing Terms](https://docs.apify.com/legal/store-publishing-terms-and-conditions.md)。

## 這次替你決定的事（都可以改回去）

| 項目 | 原本 | 現在 | 原因 |
|---|---|---|---|
| Actor 名稱（網址的一部分） | `aeo-technical-audit` | `seo-audit-ai-crawler-check` | 商店裡有人用的同類 Actor，標題都有「SEO Audit」。只查 AI 爬蟲的幾乎沒人用（近 30 天 1 到 2 人）。上架前改名不用代價，上架後改會換網址 |
| 標題 | SEO & AI-Readiness Technical Audit | Website SEO Audit & Live AI Crawler Check | 同上。41 個字元，在 Apify 建議的 40 到 50 之間 |
| 說明頁開頭 | 先講 AI 爬蟲 | 先講 SEO 稽核，AI 爬蟲實測當差異點 | 同上 |
| 說明頁的 GitHub 連結 | 有 | 拿掉 | 上架條款禁止在說明頁連到平台以外的產品或服務。GitHub 的 README 有 Gumroad 和 Agensi 的連結，會踩到。改成請你在 Apify 上公開原始碼（步驟 5） |
| 預設記憶體 | 沒寫 | 2048 MB | 要開 Chromium，1 GB 有記憶體不足的風險。第一次執行後看實際用量，夠低再降，成本會減半 |
| 定價 | 沒訂 | 每頁 0.005 美元、每站爬蟲實測 0.04 美元 | 算法在下面 |

沒動的：檢查項目、輸入欄位的名稱和預設值、計費事件的名稱、程式邏輯。

這次補上的檔案是 Apify 規定要有的：`.actor/output_schema.json`（沒有就不能發布，也不會出現在商店搜尋），
以及 `.actor/dataset_schema.json` 裡每個輸出欄位的型別和說明。欄位定義寫了之後，平台會拿它驗每一筆資料，
不合的整筆拒收，所以測試裡加了一段，把測試產生的每一列都拿來對過。

## 定價

用按事件計費（pay per event）。你拿營收的 80%，再扣掉平台用量成本。只有付費方案的使用者算營收和成本；
免費方案的使用者不算營收，他們的用量由 Apify 吸收。某個 Actor 當月算出來是負的，那個月記成 0，不會倒扣。

| 事件 | FREE | BRONZE | SILVER | GOLD | 什麼時候收 |
|---|---|---|---|---|---|
| `page-audited` | $0.005 | $0.005 | $0.0045 | $0.004 | 每稽核完一頁並寫進資料集 |
| `ai-crawler-check` | $0.04 | $0.04 | $0.036 | $0.032 | 每個網站做完一次爬蟲實測 |
| `apify-actor-start`（內建） | $0.00005 | 同左 | 同左 | 同左 | 每次啟動，每 GB 記憶體算一次。留預設值，Apify 會吸收每次執行前 5 秒的運算費 |
| `apify-default-dataset-item`（內建） | 刪掉 | | | | 錯誤列是免費寫入的，這個事件開著會對錯誤列收費 |

FREE、BRONZE、SILVER、GOLD 對應 Apify 的 Free、Starter、Scale、Business 方案。SILVER 打九折、GOLD 打八折：
這兩級的平台成本本來就比較低（每個運算單位 0.16 和 0.13 美元，對 0.2 美元），而且 Apify 的品質分數會看有沒有分級折扣。
不想分級就選單一價格，用 FREE 那一欄。

**成本怎麼算的。** 一個運算單位（CU）是 1 GB 記憶體跑 1 小時，FREE 和 BRONZE 是 0.2 美元。
2 GB 跑 1 秒是 0.000111 美元。

| 工作 | 時間 | 成本 | 售價的 80% | 剩下 |
|---|---|---|---|---|
| 爬蟲實測一個網站（26 個爬蟲各 3 次） | 約 90 秒，實測 | $0.010 | $0.032 | $0.022 |
| 稽核一頁，不含渲染 | 約 3 秒，實測 | $0.0003 | $0.004 | $0.0036 |
| 稽核一頁，含 Chromium 渲染 | 5 到 15 秒，估計 | $0.0007 到 $0.0018 | $0.004 | $0.0022 到 $0.0033 |

每頁另有約 0.0001 美元的儲存費（兩次 key-value 寫入、一次資料集寫入），已算進上表。

時間是 2026-12-25 在我的電腦上對 example.com 跑出來的：預設設定整趟 89.8 秒，爬蟲各測 1 次的版本 12.5 秒。
渲染那一段本機沒量到（稽核工具在本機找不到它要的 Chromium），15 秒是估計。平台上的實際數字要看第一次執行。

**賠錢的情況。** 遇到每個請求都很慢的網站，爬蟲實測最久會拖到大約 15 分鐘（每個請求有 12 秒的上限），
成本約 0.10 美元，收 0.04 美元。這種網站佔多少不知道。Apify 是按月按 Actor 結算，負的記成 0，所以最壞是那個月沒賺。

**同類 Actor 的價格**（2026-12-25 從商店的公開資料讀到，近 30 天使用人數在前）：

| 人數 | Actor | 價格 |
|---|---|---|
| 289 | Best Damn PageSpeed Insights Audit | 每次稽核 $0.004 |
| 62 | Complete SEO Audit Tool | 每頁 $0.04 |
| 51 | SEO Audit + AI Crawler Check | 每筆 $0.0045 |
| 32 | SEO Audit Tool - SEO Checker | 每頁 $0.005，加測速 $0.002 |
| 30 | Website SEO Audit Crawler | 每筆 $0.01 |
| 21 | Website SEO Audit Tool | 每頁 $0.005 + $0.004，啟動 $0.001 |

每頁 0.005 美元落在這一群的低價那一端。一頁加爬蟲實測是 0.045 美元，和第二名的每頁 0.04 美元接近。

**改價的規則。** 降價隨時生效。漲價或新增收費事件算重大變更：有付費使用者之後要提前 14 天通知，
每個 Actor 每月只能送一次，送出後不能取消。還沒有付費使用者時，漲價也是立刻生效。所以起價寧可訂在想要的位置，之後只降不漲。

**說明頁寫了價格。** `apify/technical-audit/README.md` 的「How much does an SEO audit cost?」那一段有價目表和四個算例。
Console 裡訂的價格和這裡不同時，那一段要跟著改，再重新組裝、推送。

## 上架步驟

帳號、密碼、身分驗證、同意條款、按發布，都要你自己做。

### 1. 開帳號，先做身分驗證

1. 到 [console.apify.com](https://console.apify.com) 開帳號，免費方案就可以。帳號的使用者名稱會出現在 Actor 的網址裡，顯示名稱會公開在商店頁，用哪個名字由你決定。
2. 收款資料和身分驗證在步驟 3 推上去之後才填得到（入口在 Actor 的 Publishing 分頁）。要準備：和證件一致的全名、身分證或駕照的清楚照片（截圖和影本會被退）。
3. **發布前先把身分驗證做完。** 沒通過驗證的開發者，Actor 不會出現在商店 API 的預設搜尋結果裡，而且款項會被扣住，滿 12 個月沒領會被沒收。

撥款：每月 11 日開前一個月的帳單，21 到 25 日撥款。PayPal 和 Wise 滿 20 美元才撥，其他方式滿 100 美元。
低於門檻的餘額放滿 12 個月也會被沒收。台灣個人能選哪幾種收款方式，要到 Payouts 頁實際看到才算數，文件沒列國家清單。

### 2. 安裝工具、組裝

```bash
npm install -g apify-cli
```

```bash
python3 apify/build.py
```

組裝結果在 `dist/apify/technical-audit/`。不要手改裡面的檔案，要改就改 `apify/technical-audit/` 再重新組裝。

### 3. 登入、推送

```bash
cd dist/apify/technical-audit
```

```bash
apify login
```

```bash
apify push
```

`apify login` 會要你登入，照畫面指示做。`apify push` 會在你的帳號下建立 `seo-audit-ai-crawler-check` 並在平台上建置，
第一次建置要幾分鐘（要拉含瀏覽器的基底映像）。

### 4. 在平台上跑第一次，記下四個數字

**先跑，再設定收費。** 收費開了但 `page-audited` 還沒訂價時，程式會拒絕執行（這是故意的，避免白做工）。

到 Actor 的頁面，輸入用預填的 `https://example.com`，其他不動，按 Start。跑完看：

| 看什麼 | 要是 | 不是的話 |
|---|---|---|
| 狀態 | Succeeded | 看 Log 最後幾行 |
| 資料集 | 1 列，`error` 是 null | 同上 |
| 執行時間 | 3 分鐘以內 | 超過 5 分鐘，每天的自動測試會失敗（見下面） |
| 用掉的運算單位 | 0.08 CU 以內 | 定價要重算：爬蟲實測超過 0.16 CU、或每頁超過 0.019 CU 就是賠錢 |
| 記憶體最高用量 | 記下來 | 低於 800 MB 的話，可以把 `actor.json` 的 `defaultMemoryMbytes` 降到 1024，成本減半 |

`content.render_gap` 那一項要有量到數字（不是 `not_measured`），代表平台上的 Chromium 有跑起來。

再跑一次 `maxPagesPerSite` 設 5、換一個有 sitemap 的網站，確認多頁沒問題，順便得到含渲染的每頁秒數。

### 5. Console 設定

**Settings 分頁**

- Actor permissions：Limited permissions（新 Actor 預設就是）。品質分數會看這一項，全權限的 Actor 排名會被壓低。
- 預設執行選項（Default run options）的 Timeout：86400 秒。一百個網站都開爬蟲實測要好幾個小時，預設的逾時太短會跑到一半被砍。
- 公開原始碼：把「Hide source files from Actor detail」取消勾選。說明頁最後一段寫了原始碼可以在商店頁看到，沒取消的話那句話就是假的。這個選項在哪個分頁我沒查到，在 Settings 或 Publishing 找。

**Publishing 分頁 → Display information**

- 圖示：上傳 `apify/store-icon.png`（512×512）。文件沒寫尺寸規定。
- 標題：

```text
Website SEO Audit & Live AI Crawler Check
```

- 說明（288 個字元，上限 300）：

```text
SEO audit for any list of pages: indexability, canonical, title, meta description, headings, hreflang, structured data and JavaScript rendering. Also sends live requests as two dozen AI crawlers to show which ones the site blocks. One row per page, with the evidence behind every finding.
```

- SEO 標題（47 個字元，建議 40 到 50）：

```text
SEO Audit Tool: Site Audit & AI Crawler Checker
```

- SEO 說明（150 個字元，建議 145 到 155）：

```text
Run a technical SEO audit on any list of URLs: indexing, on-page tags, structured data, JavaScript rendering and live AI crawler access. Pay per page.
```

- 分類：選和 SEO、網站稽核有關的。同類 Actor 在公開資料裡的分類代碼是 `SEO_ANALYTICS`、`SEARCH_ENGINES_AND_SEO`、`RUN_WEBSITE_AUDITS`、`ANALYZE_SEO_AND_MARKETING`，有的再加 `AI_TOOLS` 或 `DEVELOPER_AND_TECH`。Console 畫面上的名稱我沒看到，挑意思對得上的。

**Publishing 分頁 → Sample output**：文件說有的話會自動帶入。空的就從第一次執行的資料集匯出一列貼上。

**Publishing 分頁 → Monetization → Set up monetization**（要先填好收款資料才進得去）

1. Pricing：選 Store pricing discounts（分級折扣）。
2. Primary event：選 `page-audited`（要先在第 4 步建好，或回頭再選）。
3. Default events：Actor Start 留 $0.00005；**把 dataset item 那個事件刪掉**。
4. Additional events：新增兩個。名稱要一字不差，程式是用名稱對的。

| 名稱 | 標題 | 說明 |
|---|---|---|
| `page-audited` | Page audited | One page was audited and its row written to the dataset. Pages that could not be audited are not charged. |
| `ai-crawler-check` | Live AI crawler check | The site's entry page was requested as each AI crawler and compared with what a browser gets. Once per site in a run. Not charged when checkAiCrawlers is off. |

   價格照上面「定價」的表填。

5. Summary：進階選項的「把平台用量成本轉給使用者」不要開（會拉低品質分數，說明頁也寫了價格已含運算和儲存）。

設完再用預填輸入跑一次，確認還是 Succeeded。

### 6. 發布

在 Publishing 分頁按發布，會要你同意 Store Publishing Terms。同意前至少看這幾條：

- Actor、說明頁、說明、Issues、評論裡，都不能提供、連到或推銷平台以外的產品或服務。
- 不能操縱評論。
- 使用者在 Issues 提的問題要在 14 天內處理。
- Actor 壞掉超過 30 天，Apify 可以標成停用或下架。
- 收款只能走 Apify，不能私下收。

發布後，商店會跑上架檢查，最多 3 個工作天，通過才會出現在搜尋結果。檢查項目：有說明頁且不是範本、有輸入結構、有輸出結構、
不是預設名稱、沒被標成停用。這幾項目前都有。

## 上架後

**每天的自動測試。** Apify 每天用預填輸入（`https://example.com`）跑一次，要在 5 分鐘內成功結束、資料集不能是空的。
三天內超過一半失敗，Actor 會被標成 Under maintenance，再不修會變成 Deprecated。本機實測整趟約 90 秒，餘裕夠；
會出事的情況是 example.com 開始擋機房 IP 或變得很慢。收到 Apify 的失敗通知時，先看那一次的 Log。

**GitHub 的 README。** 上架後，`README.md` 和 `README.en.md` 裡「Actor 還沒上架」那兩處可以改成商店連結。
從 GitHub 連到 Apify 沒有限制，受限的是反方向。

**看什麼、什麼時候停。** 這是我提的起始值，你可以改：

- 上架滿 60 天時，近 30 天的外部使用者不到 5 人、收入是 0，就不再花時間在這個 Actor 上，掛著不下架。
- 參考：2026-12-25 抽樣，上架 30 到 89 天的 Actor 有 86.7% 是 0 到 1 個使用者，5.6% 有 5 人以上，2.2% 有 10 人以上。
- 判定前不加檢查項目、不加功能。能做的只有修壞掉的地方、回 Issues、調價。
- Console 看不看得到商店頁的瀏覽次數我沒查到。看得到的話，滿 300 次瀏覽還沒人用，就提前判定。

## 還沒確認的事

- 平台上的實際執行時間、記憶體和運算單位（步驟 4 會得到）。
- 含渲染的每頁秒數（本機沒量到）。
- 台灣個人實際能選的收款方式，以及要不要交稅務文件。
- 圖示的尺寸規定、分類在 Console 裡的名稱、公開原始碼那個選項的位置。
- Console 有沒有商店頁的瀏覽次數。
