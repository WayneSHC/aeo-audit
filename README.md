# aeo-audit

**開源的 AEO 稽核工具組,方法論公開可稽核。**

*[English](README.en.md)*

量測兩件事:網站能不能被 AI 搜尋引擎抓到,以及品牌在 AI 答案中實際被引用的機率。

現有的 AI 可見度工具都是黑盒——給你一個 73 分,不說怎麼算的。
這個工具反過來做:**報告裡每個數字都能指回一段可讀的程式碼**,而且刻意不給綜合分數。

核心是三支獨立的 Python 腳本。**可以直接當命令列工具用,不需要任何 AI agent**;
也可以裝成 skill,讓 agent 幫你判讀結果、排優先序、寫成人話。兩種用法算出來的是同一組數字。

---

## 一、當命令列工具用(不需要 AI agent)

```bash
git clone https://github.com/WayneSHC/aeo-audit.git
cd aeo-audit
```

技術稽核**不需要任何 API key**,因為它是直接對目標網站發 HTTP 請求,不經過第三方服務:

```bash
uv run --script skills/aeo-technical-audit/scripts/audit.py https://example.com
```

```bash
python3 skills/aeo-technical-audit/scripts/build_report.py aeo-audit-example.com-*.json
```

第一行產出 JSON(原始量測值),第二行把它轉成 HTML 報告。報告產生器只用標準函式庫,
不需要裝任何東西。

**沒有 uv 的話**,自己建虛擬環境也一樣:

```bash
python3 -m venv venv && ./venv/bin/pip install "httpx>=0.27" "protego>=0.3" "beautifulsoup4>=4.12"
```

```bash
./venv/bin/python skills/aeo-technical-audit/scripts/audit.py https://example.com
```

渲染落差偵測需要 Chromium(約 150MB,只需裝一次)。**不裝也能跑**,其餘檢測完全不受影響,
報告會標明這一項跳過:

```bash
uv run --script skills/aeo-technical-audit/scripts/render_probe.py --install
```

可見度量測需要自備 API key,三家有一組即可:

`--queries` 吃的是一個每行一題的純文字檔。範例在
[`queries.example.txt`](skills/aeo-visibility-check/queries.example.txt),複製一份改成自己的問題:

```bash
cp skills/aeo-visibility-check/queries.example.txt queries.txt
```

```bash
export PERPLEXITY_API_KEY=...   # 或 OPENAI_API_KEY / GEMINI_API_KEY
uv run --script skills/aeo-visibility-check/scripts/measure.py \
  --queries queries.txt --brand-domain example.com --brand-names "品牌名" -n 3
```

它會先估算呼叫次數與費用,等你確認才開始花錢。問題怎麼設計會直接決定結果有沒有意義,
見 [`query-design.md`](skills/aeo-visibility-check/references/query-design.md)。

量完可以產生一頁摘要(HTML,可印成 A4 PDF),或比較 24 小時內跑的兩輪,確認量尺可重現:

```bash
python3 skills/aeo-visibility-check/scripts/build_summary.py aeo-visibility-example.com-*.json
python3 skills/aeo-visibility-check/scripts/compare_runs.py 第一輪.json 第二輪.json
```

### 每個 bot 量測到什麼

JSON 裡每一個爬蟲都是一筆完整記錄,宣告層與實地探測分開列:

```json
{
  "ua": "OAI-SearchBot", "vendor": "OpenAI",
  "purpose": "retrieval", "impact": "high",
  "note": "ChatGPT 搜尋索引。擋掉等於放棄 ChatGPT 可見度。",
  "declared_allowed": true, "basis": "no-robots-txt",
  "live": {"status": 200, "bytes": 559, "blocked": false, "reason": "ok"}
}
```

`declared_allowed` 是 robots.txt 怎麼寫的,`live` 是實際帶這個 User-Agent 去要一次的結果。
兩者不一致就是被 CDN 擋了——這是只讀 robots.txt 的工具看不到的。

常用參數:

| 參數 | 作用 |
|---|---|
| `--skip-render` | 跳過渲染比對(最耗時的一項) |
| `--skip-probe` | 只看 robots.txt,不實際發 bot 請求 |
| `--confirm N` | 每個 bot 探測幾次(預設 3)。設 1 最快,但判定不可重現 |
| `--crux-key` | 帶 CrUX key 才會抓 Core Web Vitals 實地資料 |
| `-o` | 指定輸出檔名 |

**關於 `--confirm`:** CDN 的 bot 偵測是機率性的。實測 `openai.com`,同一個 UA 間隔發四次
得到 `403 / 200 / 200 / 403`(而且不是速率限制——連發八次反而全過)。所以每個 bot 探測多次,
報告上每一格都寫「幾次被擋」。**看比例,不要只看判定類別**:類別在邊界會翻面,比例不會。
細節見 [`references/methodology.md`](skills/aeo-technical-audit/references/methodology.md)。

## 二、當 AI agent 的 skill 用

差別在於 agent 會幫你決定跑什麼、解讀結果、排出修正的優先順序,並把發現寫成可以交給客戶的說明。
數字仍然全部由上面那幾支腳本算,agent 不自己推估。

Claude Code:

```bash
claude plugin marketplace add WayneSHC/aeo-audit
```

```bash
claude plugin install aeo-audit@aeo-audit
```

裝完確認元件有被抓到,應列出 `Skills (2)`:

```bash
claude plugin details aeo-audit
```

重啟後直接說人話即可:

> 幫我看看 example.com 在 AI 搜尋裡的表現

**其他 agent 平台**:`SKILL.md` 本身沒有綁定任何平台專屬的工具名稱或欄位,
唯一的硬需求是該 agent 能執行 shell 指令。但除了 Claude Code 之外我沒有實測過,
各平台的 skill 載入機制不同,請當成未驗證。

**Agensi**:技術稽核有一個精簡版放在 Agensi 技能市集,免費:
[AI Crawler Block Finder](https://agensi.io/skills/ai-crawler-block-finder-robots-txt-vs-cdn-reality)。
它檢查 AI 爬蟲可達性和 JSON-LD,不比對 JavaScript 渲染前後的頁面,也不量 Core Web Vitals。

可見度量測也有一個 Agensi 版,付費:
[AI Answer Share-of-Voice Sampler](https://agensi.io/skills/ai-answer-share-of-voice-sampler-chatgpt-brand-visibility)。
它透過 Agensi 的工具問 ChatGPT 和 Perplexity,不用自備 API key,
工具呼叫的費用另外從你的 Agensi 餘額扣。它不含 Gemini,也沒有一頁摘要和兩輪比較。
完整的兩個 skill 請照上面的步驟從這個 repo 安裝。

**Apify**:技術稽核另外包成一個 Apify Actor,多網址輸入、每頁一列英文結論,原始碼在 [`apify/technical-audit/`](apify/technical-audit/)。目前還沒上架。

## 內含的 skill

| Skill | 用途 | 需要 API key |
|---|---|---|
| `aeo-technical-audit` | AI 爬蟲可達性、SSR/CSR 渲染落差、JSON-LD、Core Web Vitals | 不需要 |
| `aeo-visibility-check` | 多引擎引用率量測、競品引用佔比 (Share of Voice) | 需要(擇一即可) |

## 這個工具的三個立場

**一、訓練型與檢索型爬蟲必須分開。**
擋掉 `GPTBot`、`ClaudeBot` 這類訓練用爬蟲**不會**影響 AI 可見度——那是版權決策。
擋掉 `OAI-SearchBot`、`PerplexityBot` 這類檢索用爬蟲才會。
把兩者混為一談,就會產出「開放 GPTBot 以提升 AI 可見度」這種錯誤建議。
少數 token 橫跨兩類:`Google-Extended` 同時控制 Google 的模型訓練,以及 Gemini App 等產品
(搜尋除外)的 grounding。本工具仍把它歸為訓練型,解讀時會說明擋掉它的可見度代價。

**二、robots.txt 是宣告,CDN 才是執行。**
真實的阻擋多半發生在 CDN 或 WAF。本工具兩層都測,還會抓「瀏覽器拿 200、bot 拿 404」
這種差別待遇——那是最陰險的一類阻擋,因為站方通常根本不知情。

**三、AI 回答具非決定性,可見度是機率值。**
同一問題問十次會有十個結果。單次量測沒有意義,所以引用率一律以 n 次採樣計算,
並輸出變異數,讓你能分辨「真的改善了」和「只是雜訊」。

## 已知限制

寫在前面而不是藏在最後:

- 可見度量測是**代理量測**。用 API 拿到的答案與使用者在 chatgpt.com 看到的不是同一件事
  (系統提示、檢索管線、個人化都不同)。不要宣稱等同產品行為。
- 單次執行是**一個時間點的快照**。趨勢、競品追蹤、排程監測需要時序資料,不在範圍內。
- Google AI Overviews 沒有官方 API,不在支援範圍。
- Core Web Vitals 與 AI 可見度**沒有直接因果關係**,本工具獨立呈現,不併入 AEO 判讀。
- AI 爬蟲清單會過期,見 `skills/aeo-technical-audit/data/ai-bots.json` 的 `list_reviewed`。

完整的計算方式與偏誤方向見
[`methodology.md`](skills/aeo-technical-audit/references/methodology.md)。

## 授權與貢獻

開源版採 **Apache-2.0**。

本專案採 open core 模式:開源版做一次性稽核,商業版做持續監測與事實庫維護,
商業版的收入用來支撐開源版的維護。因此送 PR 前需要簽署 [CLA](CLA.md)——
第一次開 PR 時機器人會提示,貼一行字即可,你保留自己的著作權。
不想簽也歡迎開 issue、回報問題、指出方法論的錯誤,那些不需要簽署。

送 PR 前請讀 [CONTRIBUTING.md](CONTRIBUTING.md)。最需要的貢獻是這兩類:

1. **AI 爬蟲清單的更正** — 名稱或用途分類有變動時。這是最需要持續維護的資料。
2. **引擎轉接層的修復** — 各家 API 介面變動頻繁,壞了請開 issue 附上錯誤訊息。

最重要的一條規則:**任何會變成報告數字的邏輯都必須放在 `scripts/` 裡,不要放進 SKILL.md 的敘述。**
方法論只能有一份實作,否則 skill 版與 CLI 版的數字會漂移,那會毀掉這個專案唯一的差異化。
