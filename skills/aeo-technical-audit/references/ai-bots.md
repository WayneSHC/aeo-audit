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

## 維護方式

`data/ai-bots.json` 的 `list_reviewed` 欄位是這份清單最後一次對照官方文件的日期。
Bot 名稱與用途變動頻繁,**建議每季複核一次**。這是本工具最需要持續維護的資料,
過期的清單會安靜地給出錯誤結論。

複核時的官方來源:

| 廠商 | 查詢方式 |
|---|---|
| OpenAI | 官方 bot 說明頁,列出 GPTBot / OAI-SearchBot / ChatGPT-User 的用途區分 |
| Google | Google Search Central 的 crawlers 文件,以及 Google-Extended 的說明 |
| Anthropic | 官方支援中心關於 ClaudeBot / Claude-SearchBot / Claude-User 的說明 |
| Perplexity | 官方文件的 PerplexityBot / Perplexity-User 說明 |
| Microsoft | Bing webmaster 文件 |
| Apple | Applebot 與 Applebot-Extended 說明 |
| Common Crawl | CCBot 說明 |

複核時要確認三件事:名稱有沒有變、用途分類有沒有變、有沒有新增的檢索型 bot。
新增檢索型 bot 是最需要即時反應的一類。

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
