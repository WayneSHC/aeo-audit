# AI 爬蟲清單與分類依據

## 為什麼分類比清單本身重要

這份清單最容易出錯的不是漏掉某個 bot,而是**把訓練用當成檢索用**。
分類錯誤會直接產出「開放 GPTBot 以提升 AI 可見度」這種錯誤建議,
那是行家一眼看穿的錯,比沒有建議更傷專業信譽。

- **檢索型 (retrieval)**:引擎在回答使用者問題時即時抓取,或維護供檢索的索引。
  擋掉 → 品牌從 AI 答案中消失。這是 AEO 的範疇。
- **訓練型 (training)**:抓取語料供模型訓練。
  擋掉 → 對現有的 AI 可見度**沒有影響**。這是版權與資料治理的範疇,
  該由法務與內容策略決定,不該由 SEO 顧問代為決定。

有些 bot 的官方說明本身就模糊(例如 Amazonbot),遇到時要在報告中標明不確定,
不要為了讓表格好看而硬歸類。

也有 bot 的官方定義本身就橫跨兩類。這份清單的處理原則:如果這個 token 是廠商提供的
**訓練退出開關**,就歸 training,再把對可見度的副作用寫進 `note`。例如 Google-Extended
同時控制模型訓練與 Gemini App 等產品的 grounding,擋掉會讓內容退出那些產品的回答,
報告要講清楚這是取捨,不能只說「不影響可見度」。

## robots.txt 不一定照字面套用的 bot

資料裡有兩個選填欄位,處理「robots.txt 這樣寫,bot 不一定這樣做」的情況。只在官方文件明講時才加:

- `"robots_txt": "may_ignore"`:官方說這個 bot 可能不理會 robots.txt,多半是使用者觸發的即時抓取
  (目前是 ChatGPT-User、Perplexity-User、Meta-ExternalFetcher、Amzn-User)。robots.txt 寫了封鎖也不算數,
  稽核照樣實測,報告的判定看實測層。站方真想擋,只能在 CDN/WAF 層處理。
- `"robots_fallback": "<另一個 bot>"`:robots.txt 沒點名這個 bot、卻點名了指定的另一個 bot 時,
  它改照那個 bot 的規則(目前只有 Applebot 照 Googlebot)。宣告層會模擬這一點,並在 `declared_via` 標明。
  官方說法模糊的不加,例如 Amzn-SearchBot「比照其他搜尋 bot」沒說是哪一個,維持寫在 `note`。

## 維護方式

`data/ai-bots.json` 的 `list_reviewed` 欄位是這份清單最後一次對照官方文件的日期。
Bot 名稱與用途變動頻繁,**建議每季複核一次**。這是本工具最需要持續維護的資料,
過期的清單會安靜地給出錯誤結論。

複核時的官方來源(網址為 2026-12-05 複核時的位置):

| 廠商 | 官方來源 |
|---|---|
| OpenAI | [Overview of OpenAI Crawlers](https://developers.openai.com/api/docs/bots):GPTBot / OAI-SearchBot / ChatGPT-User 的用途區分 |
| Google | crawling infrastructure 站的 [common crawlers](https://developers.google.com/crawling/docs/crawlers-fetchers/google-common-crawlers)、[user-triggered fetchers](https://developers.google.com/crawling/docs/crawlers-fetchers/google-user-triggered-fetchers)、[Google-Extended](https://developers.google.com/crawling/docs/google-extended) 與 [changelog](https://developers.google.com/crawling/docs/changelog);AI Overviews/AI Mode 的退出開關見 [Search generative AI control](https://support.google.com/webmasters/answer/16908024) |
| Anthropic | [ClaudeBot / Claude-SearchBot / Claude-User](https://support.claude.com/en/articles/8896518-does-anthropic-crawl-data-from-the-web-and-how-can-site-owners-block-the-crawler);代理瀏覽器另見 [Claude-Agent](https://support.claude.com/en/articles/18234133-how-do-anthropic-hosted-browsers-identify-themselves-when-they-browse-the-web-on-a-user-s-behalf) |
| Perplexity | [Perplexity Crawlers](https://docs.perplexity.ai/docs/resources/perplexity-crawlers) |
| Microsoft | [Which crawlers does Bing use?](https://www.bing.com/webmasters/help/which-crawlers-does-bing-use-8c184ec0);Copilot 與 grounding 的用法見 [Bing Webmaster Guidelines](https://www.bing.com/webmasters/help/webmaster-guidelines-30fba23a) |
| Apple | [About Applebot](https://support.apple.com/en-us/119829):Applebot 與 Applebot-Extended |
| Meta | [Meta Web Crawlers](https://developers.facebook.com/docs/sharing/webmasters/web-crawlers) |
| Amazon | [Amazonbot / Amzn-SearchBot / Amzn-User](https://developer.amazon.com/amazonbot) |
| DuckDuckGo | [DuckAssistBot](https://duckduckgo.com/duckduckgo-help-pages/results/duckassistbot) |
| Mistral | [Mistral crawlers](https://docs.mistral.ai/robots) |
| Common Crawl | [CCBot](https://commoncrawl.org/ccbot) |
| Diffbot | [Does Diffbot respect robots.txt?](https://docs.diffbot.com/docs/does-crawl-respect-robotstxt) |
| ByteDance | 找不到公開的官方文件,Bytespider 的描述只能依第三方觀察 |
| Cohere | [Cohere Web Crawlers](https://docs.cohere.com/docs/cohere-web-crawlers):官方表示目前沒有爬網訓練用的 bot,所以清單不收 Cohere |

複核時要確認五件事:名稱有沒有變、用途分類有沒有變、有沒有新增的檢索型 bot、
官方對 robots.txt 的遵守方式有沒有變(對應 `robots_txt`、`robots_fallback`)、官方文件有沒有搬家(Google、OpenAI、Perplexity 的爬蟲文件在 2025–2026 年都換過網址)。
新增檢索型 bot 是最需要即時反應的一類。

### 查過但刻意不收的

下面這些在複核時查過,不收的理由記在這裡,下次複核不必重查:

- **AI 代理瀏覽器**:Google-Agent、Claude-Agent。它們代使用者操作網站(訂位、加入購物車),
  不是回答問題時的抓取。Google-Agent 屬於通常不理會 robots.txt 的 user-triggered fetcher;
  Claude-Agent 官方說它和 Anthropic 的 robots 分開管理,要用 UA 加官方 IP 清單在 CDN/WAF 層處理。
  宣告層的問題已經能用 `robots_txt: may_ignore` 處理,不收的理由剩兩個:它們不是回答問題時的抓取,
  資料也只有 retrieval / training 兩類;而且官方要用 IP 清單辨識,本工具的實測只換 User-Agent,
  量不出 CDN 對真正代理的處置。
- **廣告與連結預覽**:OAI-AdsBot、Meta-ExternalAds、AdIdxBot、FacebookExternalHit 等,
  不影響 AI 回答,也不是訓練。
- **只抓使用者指定網址的工具**:Google-GeminiNotebook(原 Google-NotebookLM)、Diffbot-User。
- **不是 bot 的訓練偏好訊號**:IETF aipref 工作小組草案的通用「不得用於 AI 訓練」訊號。
  Anthropic 自 2026-10-30 起逐步承認;Google 表示 2027 年初支援,文件寫法是
  `user-agent: __usage_ai-training`。本工具目前不判讀它。
- **Search Console 的 Search generative AI 控制項**:2026-08-31 起全球可用,站方不必擋 Googlebot
  就能讓網站退出 AI Overviews、AI Mode。這是站內設定,外部偵測不到,所以遇到「Googlebot 放行、
  AI Overviews 卻從不引用」時,要提這個可能。

## robots.txt 解析為什麼不自己寫

group 合併、`User-agent` 大小寫、最長前綴匹配、`Allow` 覆蓋 `Disallow` 的優先序、
萬用字元與 `$` 結尾——這些規則的邊角案例很多,自己實作幾乎一定會有偏差。
本工具用 `protego`(Scrapy 生態的實作)。

一個常見誤判:**robots.txt 回 404 時,依標準應視為全部放行**,不是全部禁止。
腳本會在 `basis` 欄位標明 `no-robots-txt`,報告要據實說明結論的依據。

## 只看 robots.txt 為什麼不夠

robots.txt 是站方的**宣告**,是一份請求而非強制。實際的阻擋執行層通常在:

- CDN 的 bot 管理功能(Cloudflare Bot Fight Mode 等)
- WAF 規則
- 伺服器層的 User-Agent 黑名單
- 速率限制(429)
- 只對非瀏覽器 UA 回傳精簡版或空白頁

最後一項最難發現,因為狀態碼是 200。腳本用「與瀏覽器 UA 的回應位元組數比較」
來抓這種情形,低於 40% 即標記為疑似差別供稿。這個閾值是啟發式的,
報告中要標明它是訊號而非定論,建議人工複驗。
