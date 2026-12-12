# Gumroad 上架資料

填 Gumroad 商品頁用的文案和步驟。區塊裡的文字直接貼，其他是給自己看的說明。

套件用 `python3 gumroad/build.py` 產生，輸出在 `dist/gumroad/aeo-audit-<版本>.zip`。內容取自目前的 commit，
外掛的檔案有未 commit 的改動時會直接報錯。不要手改 `dist/` 裡的檔案。

規則和數字是 2026-12-09 讀 Gumroad 說明中心查到的，之後可能會變：
[Adding a product](https://gumroad.com/help/article/149-adding-a-product)、
[Getting paid](https://gumroad.com/help/article/13-getting-paid)、
[Gumroad Discover](https://gumroad.com/help/article/79-gumroad-discover)、
[Gumroad's fees](https://gumroad.com/help/article/66-gumroads-fees)、
[Pricing](https://gumroad.com/pricing)。

## 帳號設定（第一次上架前）

1. **收款**：Settings → Payments。Gumroad 對台灣是匯新台幣到台灣的銀行帳戶，不付美元。
   - 沒設收款方式，商品可以存草稿，但不能發布。
   - 要準備有照片的政府證件和台灣居住證明。
   - 餘額滿 US$100 才撥款，可選每週、每月或每季。每筆銷售要在餘額裡放滿 7 天。
   - 台灣的銀行帳戶是週二撥款，匯款要 2–7 個工作天。
   - 第一次累積到約 US$100、3–4 筆銷售時，Gumroad 會做 1–3 週的帳號審核。不要自己買自己的商品測試，會被當成詐欺；用後台的 test purchase。
2. **費用**：沒有月費。每筆抽 10% + US$0.50，刷卡手續費 2.9% + US$0.30 另計；買家用 PayPal 付款的，另扣 PayPal 的手續費。
   從 Gumroad Discover 推薦成交的抽 30%，已含手續費。$0 的下載不收費。
   例：一筆 US$5 的刷卡銷售，扣掉 US$1.00 + US$0.45，實拿約 US$3.55。
3. **稅**：Gumroad 是登記的賣方（merchant of record），各國的銷售稅由它代收代繳。你自己的所得稅還是要自己報。
4. **Discover（站內推薦）**：新帳號一開始上不了。要先填好收款設定、靠真實銷售累積 US$100 餘額，再通過約 3 週的審核；
   商品本身也要有一筆成功的銷售、選好分類、開著評分。所以一開始的買家要靠你自己帶，例如 GitHub README。

---

## aeo-audit（$0 起自由出價）

2026-12-09 決定：照開源版打包，買家輸入 0 就能下載，也能自己決定付多少。頁面寫明 GitHub 上免費。

2026-12-10：草稿建好了（商品頁、zip、Share 分頁都存了）。收款設定要填銀行帳號才算設好，
決定先放草稿，銀行資料準備好再設收款、發布。證件照和居住證明可以晚點交，Stripe 會等有銷售後才要。

| 欄位 | 內容 |
|---|---|
| 商品類型 | Digital product |
| 價格 | `0+`（在最低價後面加 `+` 就是自由出價）。商品幣別是美元，從台灣開預覽頁顯示的是 NT$0+ |
| 網址 | `aeo-audit` |
| Call to action | I want this! |
| 檔案 | `dist/gumroad/aeo-audit-<版本>.zip`，放在 Content 分頁 |
| 封面、縮圖 | 2026-12-10 做好並上傳到草稿：封面 2560×1440，縮圖 1200×1200，都是 PNG，圖檔沒放進這個 repo。Gumroad 的規定：封面要橫式、至少 1280×720px、72 DPI；縮圖要正方形、至少 600×600px。圖上的字是照下面的文案寫的，包括「26 AI CRAWLERS」和「2 SKILLS」這兩個數字；文案或數字改了，圖要重畫 |
| 評分 | 開著（Discover 的條件） |

### 名稱

```
aeo-audit：AI 爬蟲與 AI 引用率稽核外掛｜AI Crawler and AI Citation Audit for Claude Code
```

2026-12-12：加上英文副標，原本結尾的「（Claude Code）」併進英文那一段。草稿已經改成這個名稱，其他欄位沒動。

### Description

照下面的分段貼上，小標題用編輯器的標題樣式；以「- 」開頭的幾行，貼上後選取起來套用項目清單格式。
貼完檢查「已知限制」裡的 SKILL.md：編輯器會把它自動轉成指向 skill.md 的連結，要取消連結。

```
大部分 AI 可見度工具會給你一個 73 分，卻不說怎麼算的。aeo-audit 反過來做：報告裡每個數字都能指回一段看得懂的程式碼，而且刻意不給總分。

它量兩件事。

AI 爬蟲到底抓不抓得到你的網站（aeo-technical-audit）
- 用 26 個 AI 爬蟲的身分各要一次頁面，對照 robots.txt 寫的和伺服器實際回的。CDN 或防火牆專門擋機器人的規則，只看 robots.txt 的工具抓不到。
- 每個爬蟲測 3 次，報告寫「3 次裡被擋幾次」。CDN 擋機器人常常時擋時放，測一次說不準。
- 檢索用的爬蟲（例如 OAI-SearchBot）和訓練用的爬蟲（例如 GPTBot）分開判讀。擋 GPTBot 不會讓 ChatGPT 搜尋找不到你，擋 OAI-SearchBot 才會。
- 比對 JavaScript 執行前後的頁面，抓出 AI 爬蟲只拿到空殼的頁面。這一項要裝 Chromium，不裝也能跑其他檢查。
- 檢查 JSON-LD 的語法錯誤、缺少的公司資料，以及和頁面內容對不上的 FAQ。
- 不需要任何 API key。

品牌在 AI 回答裡被引用的機率（aeo-visibility-check）
- 同一組顧客會問的問題，對 ChatGPT、Perplexity 或 Gemini 各問好幾次。
- 「被引用」和「被提及」分開算，附上變異數，分得出是真的變好還是雜訊。
- 列出 AI 回答引用的所有網域，看得到競品、媒體、論壇各佔多少。
- 要自備 OpenAI、Perplexity 或 Gemini 其中一家的 API key。開跑前會先估算呼叫次數和費用，等你確認才花錢。

報告與用法
HTML 報告是繁體中文。也可以不透過 AI agent，直接當命令列工具用，算出來的數字一樣。

適合誰
- SEO、AEO 顧問：交給客戶的數字每一個都查得到來源。
- 想知道為什麼 ChatGPT、Perplexity 找不到自家網站的行銷人。
- 管 CDN、防火牆的工程師：看到哪一條規則擋了 AI 搜尋爬蟲，附狀態碼當證據。

關於價格
aeo-audit 在 GitHub 以 Apache-2.0 授權開源，免費：https://github.com/WayneSHC/aeo-audit
這裡的檔案和 GitHub 上的版本相同，另外附中英文安裝說明。輸入 0 就能下載。想支持後續維護（AI 爬蟲清單每季複核一次），付多少由你決定。

已知限制
- 可見度量測是間接量測：透過 API 拿到的回答，和使用者登入 ChatGPT 看到的不一樣。
- 每次執行是一個時間點的快照，不做排程監測。
- 不支援 Google AI Overviews，它沒有官方 API。
- 測試只換 User-Agent、不換 IP。CDN 如果用 IP 驗證爬蟲，結果可能誤判，要對照 CDN 的紀錄。
- 只在 Claude Code 上實測過。SKILL.md 沒有綁定平台，但其他 agent 沒驗證過。

需求
Python 3.10 以上（建議裝 uv），以及能執行 shell 指令的 AI agent。

English
aeo-audit is an open-source (Apache-2.0) AEO audit toolkit for Claude Code with two skills. The technical audit requests your page as 26 AI crawlers and compares robots.txt with what your server or CDN actually returns, checks rendered vs. static pages and validates JSON-LD. It needs no API keys. The visibility check asks your customer questions several times on ChatGPT, Perplexity or Gemini and reports citation and mention rates with their spread. It needs one API key from any of the three. Every number traces back to a readable script, and there is no composite score. Reports are in Traditional Chinese. It's free on GitHub. Pay what you want here, or enter 0 to download.
```

### Summary

Call to action 下面那一行。

```
2 個 skill，附 Python 腳本，報告是繁體中文。GitHub 上開源免費，這裡付多少由你決定。
```

### Additional details

一列一組，左邊填 Attribute，右邊填 Value。

| Attribute | Value |
|---|---|
| 授權 | Apache-2.0 |
| 版本 | 0.2.0（重新組裝時照 `plugin.json` 改） |
| 需求 | Python 3.10+、Claude Code |
| 報告語言 | 繁體中文 |
| API key | 技術稽核不需要；可見度量測需要 OpenAI、Perplexity 或 Gemini 擇一 |

### Content 分頁

上傳 zip，下面貼 `gumroad/INSTALL.md` 的全文，買家在下載頁就看得到安裝步驟。
編輯器不吃 Markdown：`##` 小標題要改用標題樣式，指令要放進程式碼區塊。

### Share 分頁

| 欄位 | 值 |
|---|---|
| 分類 | Software Development > Web Development |
| Product type | Plugin/Extension |
| Language | Python |
| Framework | 不填，選項裡沒有適用的 |
| Includes source code | 開 |
| License | Extended commercial（2026-12-10 決定）。選項只有 Personal、Commercial、Extended commercial，沒有 Apache-2.0，選最接近的；實際授權還是看 zip 裡的 Apache-2.0 |
| 標籤 | `aeo`、`geo`、`seo`、`ai-search`、`claude-code`、`chatgpt`、`perplexity`、`robots-txt` |

2026-12-10 在後台查的：

- 沒有 SEO 分類。名稱有 AI 的分類只有 Software Development > PHP Scripts > AI Tools，這個外掛是 Python，不適用。
  另一個接近的是 Business & Money > Marketing & Sales > Analytics。
- 選了分類才會出現 Product type 到 License 這幾欄，是 Discover 的篩選條件。
- 標籤最多 10 個，每個 2–20 字元。

### 上架步驟

1. `python3 gumroad/build.py`，確認印出的版本和 commit。
2. Products → New product → Digital product，名稱貼上面那一行，價格填 `0+`。
3. 貼 Description、Summary、Additional details，Call to action 選 I want this!，網址改成 `aeo-audit`。
4. Content 分頁上傳 zip，貼安裝說明。
5. Share 分頁選分類、填分類下面的欄位、加標籤。
6. 確認 Settings → Payments 設好了，沒設就不能發布。
7. 按 Publish。
8. 用 test purchase 走一次結帳，下載 zip，照安裝說明裝一次。
   未發布時商品頁顯示「This product is not currently for sale」，買不了，所以排在發布之後。

### 維護

外掛改版（`plugin.json` 的版本變了）：commit 之後重新組裝，在 Content 分頁換掉 zip，Additional details 的版本跟著改。
