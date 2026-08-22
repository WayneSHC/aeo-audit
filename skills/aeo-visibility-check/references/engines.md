# 引擎轉接層:差異、限制與維修

## 這一層為什麼會壞

各家 API 介面變動頻繁,欄位改名、參數重命名、模型下架都會發生。
`scripts/measure.py` 刻意把每個引擎壓縮成一個小函式,回傳統一的
`{answer, citations}`,壞掉時只需要修那一格,不會波及其他引擎或統計邏輯。

回傳 `{"error": ...}` 的樣本會被記錄但不計入分母,所以單一引擎失效
不會讓整份量測變成垃圾——但 `failed_samples` 不為零時報告必須說明。

## 各引擎的取用方式

| 引擎 | 端點 | 引用來源欄位 | 環境變數 |
|---|---|---|---|
| Perplexity | `/chat/completions`(Sonar 系列) | `citations` 或 `search_results[].url` | `PERPLEXITY_API_KEY` |
| OpenAI | Responses API + web search 工具 | `output[].content[].annotations[].url` | `OPENAI_API_KEY` |
| Gemini | `generateContent` + Google Search grounding | `groundingMetadata.groundingChunks[].web.domain` | `GEMINI_API_KEY` |

模型名稱寫在 `ENGINES` 字典裡,是最常需要更新的地方。

### Gemini 的 uri 不能拿來當來源網域

`groundingChunks[].web.uri` 回傳的**不是出版商網址**,而是 Google 的轉址包裝:

```json
{"web": {"uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/...",
         "title": "aljazeera.com", "domain": "aljazeera.com"}}
```

拿 `uri` 去解析網域,每一筆引用都會變成 `vertexaisearch.cloud.google.com`——
品牌引用率永遠是 0,Share of Voice 全部塌成同一格,而且**看起來像是真的沒被引用**,
不會有任何錯誤訊息。真正的來源在 `web.domain`(較舊的回應只有 `web.title`,
實務上放的也是網域)。

`OPAQUE_DOMAINS` 列的就是這類轉址網域。兩個欄位都抽不出來時,該筆引用**不計入**,
而不是記成 Google——寧可少算,也不要製造一個假的第一名。

新增引擎時務必先確認:回傳的 URL 是真實來源,還是被包過一層轉址。

## 代理量測與產品行為的落差

這是整個 skill 最需要誠實面對的地方。API 拿到的結果與消費者產品的落差來源:

- **系統提示不同** — 產品端有大量未公開的指示,影響回答長度、引用密度、拒答邊界。
- **檢索管線不同** — 產品端可能有查詢改寫、多輪檢索、重排序,API 端通常較簡化。
- **個人化** — 產品端有記憶、歷史、帳號設定。
- **地區與語言** — API 呼叫的地理來源與使用者不同。
- **時間** — 索引隨時在變。

其中 Perplexity 的 Sonar API 最接近其產品行為(檢索是產品核心且 API 原生回傳 citations);
OpenAI 與 Gemini 的落差較大。報告中若要比較引擎間的引用率,要提醒這個落差,
**不要把跨引擎的數字直接並排比較高低**——那等於用不同的尺量不同的東西。

## 沒有 API 的引擎

Google AI Overviews 沒有官方 API。要納入量測只能透過第三方 SERP 抓取供應商,
牽涉成本、穩定性與合規風險,不在本開源工具範圍內。
若客戶明確要求,應單獨評估並在合約中說明資料來源與風險。

## 成本

`COST_PER_CALL` 是量級估算,不是帳單。帶檢索的呼叫成本以輸出 token 為大宗,
且各家對搜尋工具另有計價。這個數字存在的目的是讓使用者在按下執行前有概念,
避免被帳單嚇到——那是最主要的留存殺手。

實際成本以各家帳單為準,報告不應宣稱精確費用。
