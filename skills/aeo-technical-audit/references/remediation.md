# 常見問題的具體修法

建議要寫到能直接執行。停在「建議優化結構化資料」對客戶毫無幫助。

## 檢索型 bot 被 robots.txt 封鎖

給出 diff,不要只描述。

```diff
  User-agent: *
  Disallow: /admin/

+ # 允許 AI 搜尋引擎的即時檢索(影響品牌在 AI 答案中的可見度)
+ User-agent: OAI-SearchBot
+ Allow: /
+
+ User-agent: ChatGPT-User
+ Allow: /
+
+ User-agent: PerplexityBot
+ Allow: /
+
+ User-agent: Claude-SearchBot
+ Allow: /
```

`ChatGPT-User` 這類官方說可能不理會 robots.txt 的 bot(資料標 `robots_txt: may_ignore`),
Allow 只是表明立場;它們實際會不會被擋,看的是下一節的 CDN/WAF。

同時說明:是否要一併開放 `GPTBot`、`ClaudeBot` 等**訓練型** bot,
是獨立的版權決策,與 AI 可見度無關,建議交由法務與內容策略判斷。
不要把兩件事包成同一個建議。

`Google-Extended` 也交給法務決定,但要多講一句:擋掉它,內容也會退出 Gemini App 等
Google 生成式 AI 產品(搜尋除外)的 grounding;開放它,就等於同意 Google 拿內容訓練模型。
這是取捨,兩邊的代價都要讓客戶知道。

## 實測層被 CDN / WAF 阻擋

robots.txt 改了沒用,要動的是 CDN 設定。方向:

1. 在 CDN 的 bot 管理中把檢索型 AI bot 加入允許清單。
2. 若使用 Cloudflare Bot Fight Mode 之類的功能,確認它不會攔截已驗證的 AI bot。
3. 檢查是否有針對非瀏覽器 UA 的自訂規則或速率限制。
4. 各家 AI 廠商多有公開的 IP 範圍,可用來做更精確的允許規則,
   比單純比對 User-Agent 安全(UA 可偽造)。

## 想擋卻擋不住:不理會 robots.txt 的 bot

客戶若基於版權或負載,想擋 `robots_txt: may_ignore` 的 bot,robots.txt 寫 Disallow 不夠,
要在 CDN/WAF 依 User-Agent 加上廠商公開的 IP 範圍設規則。同時講清楚代價:這幾個都是使用者提問時
觸發的即時抓取,擋掉之後,使用者在 ChatGPT、Perplexity 等產品裡貼上你的網址或問到相關問題時,
AI 就讀不到你的頁面。

## 差別待遇 / 差別供稿

瀏覽器拿 200、bot 拿 404 或拿到精簡版。常見成因:

- 依 UA 分流的伺服器邏輯(舊的行動版 / 桌面版分流殘留)
- 個人化或 A/B 測試框架對無 cookie 的訪客回傳空殼
- 地理或裝置判斷把非瀏覽器 UA 導向錯誤路由

修法要看實作,但共通原則:**對無 cookie、無 JS 的訪客也要回傳完整的主內容**。
這同時對 AI 與無障礙有利。

## 渲染落差

依成本由低到高:

1. **關鍵事實靜態化** — 成本最低。價格、規格、營業時間、FAQ 答案這類會被引用的事實,
   直接寫進初始 HTML,不要等 API 回來才注入。多數情況這一步就解決八成問題。
2. **同構渲染 / SSR** — Next.js、Nuxt 等框架的伺服器端渲染。
3. **預渲染 (prerender)** — 對爬蟲提供預先渲染的版本。注意不要做成內容不一致,
   那會被視為 cloaking。
4. **靜態產生 (SSG)** — 內容變動不頻繁的頁面最適合。

## JSON-LD

語法錯誤先修,那是整塊被忽略。之後補齊:

```json
{
  "@context": "https://schema.org",
  "@type": "Organization",
  "@id": "https://example.com/#organization",
  "name": "品牌名稱",
  "url": "https://example.com/",
  "logo": "https://example.com/logo.png",
  "sameAs": [
    "https://www.linkedin.com/company/...",
    "https://www.wikidata.org/wiki/...",
    "https://www.facebook.com/..."
  ]
}
```

`sameAs` 的價值在於把品牌實體連到外部權威來源,幫助引擎消歧義。
連到自家其他頁面沒有意義。

`@id` 要跨頁一致,讓不同頁面的標記指向同一個實體。

## E-E-A-T 的誠實說法

E-E-A-T **不是能靠改寫句型做出來的**。Experience 與 Authoritativeness 來自
作者身分、原創數據、外部提及與連結。工具能做的是**補齊可機讀訊號**:

- 作者署名與 `author` schema(連到真實的作者頁)
- 明確的更新日期 `dateModified`
- 引用來源
- 具體數字與原創數據

最後一項效果最大。LLM 明顯偏好引用有獨家數據與具體數字的頁面,
這比任何句型調整都有效。建議客戶投資在產出原創數據上,而不是重寫既有文案。

## 內容結構:答案先行

AI 檢索偏好能直接抽取的結論。三層式結構:

1. **結論層** — 2 至 4 句,直接回答問題,不要鋪陳。
2. **佐證層** — 數據、表格、具體條件與例外。
3. **延伸層** — 工具、下一步、相關連結。

注意:大量套用同一模板會造成內容同質化,Google 的 spam policy 明列
scaled content abuse。重寫稿必須經人工審核才發布,不要自動化上線。
