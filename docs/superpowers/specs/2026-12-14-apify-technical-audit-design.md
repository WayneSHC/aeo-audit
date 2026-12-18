# Apify 技術稽核 Actor 設計

日期：2026-12-14。狀態：主官已核准（2026-12-14，「兩段都做」）。

## 目的與原因

把 `aeo-technical-audit` 現有的檢查包成 Apify Actor，按次計費，賣給國際買家。
它不需要 API key，也不需要跑業務，可以用等可見度量測 API key 的空檔做。

2026-12-14 在 Apify Store 量到的事實決定了範圍：

- 只檢查「AI 爬蟲有沒有被 robots.txt 擋住」的 Actor 至少有 8 個，累計使用者各 2 到 6 人。
- 標題帶「SEO 稽核」的 Actor 才有人用：領先者月活躍 72 人（每千頁 30 美元起），
  「SEO 加 GEO、AEO」的月活躍 30 人（每千筆 4.30 美元起）。

所以只包現有四項檢查不夠，要補上基本的頁面 SEO 檢查，而且一次能查多頁。

## 目標

- 輸入多個網址，每頁輸出一列英文結論，附上每項檢查的證據值。
- 沿用 repo 的方法論：不給綜合分數；每個判定都對得回程式碼和量到的數字。
- `audit.py` 的數字維持單一來源，Actor 不重算任何它已經算過的東西。
- 純邏輯都能用標準函式庫測試；Apify SDK 只出現在一支很薄的進入點。

## 不做

- HTML 報告（現有的 `build_report.py` 是中文版，第一版不翻譯）。
- Core Web Vitals（要 CrUX API key）。
- 全站爬取。多頁只從 sitemap 取前 N 頁，不追連結。
- 在本 repo 之外建立帳號、上架、定價。這些由主官操作。

## 反目標

- 不能讓 skill 版和 Agensi 版的行為改變。`audit.py` 只新增欄位。
- 不能對目標站造成過量請求：AI 爬蟲實測每個網站只做一次，不是每頁一次。
- 不寫「保證」「合規」「排名提升」這類字眼。

## 做法比較

| 做法 | 內容 | 取捨 |
| :--- | :--- | :--- |
| A. 只包裝 | 現有四項檢查、單頁 | 最快；會落在累計 2 到 6 人的那一群 |
| **B. 包裝加基本 SEO 檢查（採用）** | A 加上頁面 SEO 檢查與 sitemap 取頁 | 工作量約為 A 的三倍；進得了有人用的類別 |
| C. 完整 SEO 稽核加 0 到 100 分 | 對標領先者 | 要數週；綜合分數違反本 repo 的方法論 |

主官選 B，分兩段實作（先包裝，再補 SEO 檢查），兩段都做完再上架。

## 設計

### 目錄

```
apify/
  build.py                  組裝出可上架的目錄 dist/apify/technical-audit/
  technical-audit/
    .actor/actor.json
    .actor/input_schema.json
    .actor/dataset_schema.json
    Dockerfile
    requirements.txt
    README.md               英文，Apify 會拿它當商店頁
    src/
      main.py               Apify SDK 進入點（唯一 import apify 的檔案）
      actor_run.py          一次執行的流程與計費規則（SDK 由外面傳進來，可以不靠 SDK 測）
      actor_input.py        輸入驗證與正規化
      onpage.py             頁面 SEO 量測（標準函式庫）
      sitemap.py            sitemap 探索與解析（標準函式庫）
      findings.py           量測結果 → 英文結論與輸出列
      actor_extras.py       渲染探測（不經 uv，直接用當前直譯器）
      netguard.py           每次請求前檢查目標是不是公開位址
      egress_proxy.py       本機過濾代理，瀏覽器的流量全部經過它
      runner.py             每個網站的執行流程，也是不需要 Apify 的 CLI
```

模組是平鋪的，不做成 package。組裝時把 `audit.py`、`render_probe.py` 複製到 `src/`，
`ai-bots.json` 複製到 `data/`；在 repo 裡執行時，`runner.py` 改從 skill 目錄載入它們。
`dist/` 本來就被 git 忽略，做法和 `agensi/build.py` 一致。

### 輸入

| 欄位 | 型別 | 預設 | 範圍 |
| :--- | :--- | :---: | :--- |
| `urls` | 字串陣列 | 必填 | 1 到 100 個 |
| `maxPagesPerSite` | 整數 | 1 | 1 到 50。大於 1 時，其餘頁面從該站的 sitemap 取 |
| `checkAiCrawlers` | 布林 | true | 對每個網站的第一頁做 AI 爬蟲實測 |
| `probeConfirmations` | 整數 | 3 | 1 到 5，每個 bot 的實測次數 |
| `renderCheck` | 布林 | true | 用 Chromium 比對渲染前後的主內容 |
| `timeoutSecs` | 整數 | 25 | 5 到 60 |

網址沒寫協定時補 `https://`。只接受 http 和 https。`localhost`、`.local`、`.internal`
和私有、迴環、link-local 的 IP 位址一律拒絕。本機測試用 `AEO_ACTOR_ALLOW_HOSTS`（逗號分隔的主機名稱）
逐一放行，不提供整個關掉檢查的開關。

### 流程（每個起始網址）

1. 抓 `robots.txt`，找出 sitemap；`maxPagesPerSite` 大於 1 時取同主機的前 N−1 個網址。
2. 每一頁以瀏覽器 UA 抓一次 HTML，先交給 `onpage.analyze()`（便宜的先做，做不了就不必花
   幾分鐘實測）。
3. 再呼叫 `audit.audit()`。它自己要抓的頁面與 `robots.txt` 由連線層重播剛才抓到的回應，
   所以兩邊量的是同一份內容。只有第一頁做 AI 爬蟲實測，其餘頁面 `skip_probe=True`。
4. `findings.build_row()` 把兩邊的結果合成一列。網站層級的結論（robots.txt、
   AI 爬蟲實測、sitemap）只掛在第一頁那一列。
5. 單頁失敗不中斷整批：輸出一列帶 `error` 的結果，不計費。

整次執行共用一份「已稽核頁面」與「已做過網站層級檢查的網站」清單：

- 同一頁不稽核兩次，不論它是被列在輸入裡、出現在 sitemap，還是由別的網址轉址而來。
  比對時把百分比編碼與國際化網域的兩種寫法視為同一個網址。
- 同一個網站（最終網址的 scheme 加主機）列了好幾個網址時，第一個是該站的第一頁，
  其餘各當一頁稽核：不再實測、不再從 sitemap 取頁。

每個請求有大小上限（解壓縮後 5 MB）與總時限（讀取逾時的兩倍），每一頁的檢查另有時間額度
（6 倍逾時，加上每個實測請求 12 秒）。額度用完就停掉那一頁，輸出不計費的錯誤列。

### 輸出

每頁一列。攤平的欄位給試算表用（`url`、`finalUrl`、`httpStatus`、`indexable`、`title`、
`titleLength`、`canonicalStatus`、`h1Count`、`mainContentChars`、`staticContentState`、
`likelyJsShell`、`sentenceCoverage`、`jsonLdTypes`、`aiBotsBlocked`、`issueCount`、
`warningCount` 等），加上 `findings` 陣列：每項檢查一筆
`{check, severity, message, evidence}`。完整的原始稽核 JSON 另存到 key-value store，
列上的 `rawAuditKey` 指向它（原始 JSON 的文字說明是繁體中文）。

嚴重度五種：`issue`（客觀上讀不到或不會被收錄）、`warning`、`info`（只報量到的值，
不下判斷）、`pass`、`not_measured`。長度類的量測一律是 `info`，因為沒有官方上限。

| 檢查 | `issue` | `warning` |
| :--- | :--- | :--- |
| `http.status` | 不是 200 | 連續兩次以上的轉址（一次轉址是 `info`） |
| `indexing.robots_meta` | `noindex`（meta 或 `X-Robots-Tag`） | — |
| `indexing.canonical` | 指向別的網址；多個且互相衝突 | 沒有 |
| `onpage.title` | 沒有 | 多個 |
| `onpage.meta_description` | — | 沒有；多個 |
| `onpage.h1` | — | 沒有；多個 |
| `onpage.lang` | — | 沒有 |
| `onpage.hreflang` | — | 有宣告但缺自我參照 |
| `onpage.viewport` | — | 沒有 |
| `onpage.open_graph`、`onpage.images_alt` | — | —（`info`） |
| `content.static_main` | 疑似 JS 空殼 | `empty` 或 `thin` 但沒有 JavaScript 證據 |
| `content.render_gap` | 句子涵蓋率低於 0.5 | 低於 0.9 |
| `structured_data.jsonld` | JSON-LD 語法錯誤 | — |
| `structured_data.faq_visible` | — | FAQ 答案不在可見內容裡 |
| `robots.declared` | 高或中影響的檢索型 bot 被 robots.txt 擋 | 低影響的檢索型 bot 被擋 |
| `site.robots_txt` | — | 抓不到（非 200、非 404） |
| `site.ai_crawlers_live` | 高或中影響的檢索型 bot 實測被擋 | 間歇性阻擋；低影響的被擋 |
| `site.sitemap` | — | 找不到 |

訓練用 bot 被擋一律是 `info`：那通常是站方刻意的選擇。

### `audit.py` 的變更

實測結果目前只有 `reason` 一段文字說明原因，其中兩種只有中文。新增 `reason_code`：
`ok`、`http_block`、`challenge_page`、`server_error`、`network_error`、
`differential_status`、`differential_size`、`intermittent`、`skipped`、
`declared_disallowed`。`reason` 原樣保留，`schema_version` 不變。

### 計費

按事件計費，兩個事件，單價都在 Apify Console 設定，不寫在程式裡：

- `page-audited`：每成功稽核並輸出一頁計一次。
- `ai-crawler-check`：每個網站一次，只在真的發出 AI 爬蟲實測請求時才計。

分成兩個事件的原因：按事件計費時運算成本由開發者負擔，而實測一個網站要兩三分鐘運算
（26 個 bot × 3 次、間隔 1.5 秒），其餘檢查每頁只要幾秒。只有一個事件的話，單價不是讓
多頁稽核太貴，就是讓單頁稽核賠錢。

失敗的頁面不計費。每做一件事之前先看買家設定的花費上限還夠不夠：不夠付實測就跳過實測
（結論標為未量測並說明原因），不夠再付一頁就停止。估算時把 Apify 內建的每筆資料事件
（`apify-default-dataset-item`）一起算；這個事件不要定價，否則錯誤列也會被收費。

順序是先寫入結果列、再收實測的費用，寫入失敗就不收。

每輸出一列就把進度存進該次執行的 key-value store（`AUDIT-STATE`）。平台搬移容器或使用者按
Resurrect 時，容器會帶著同一份輸入與儲存重新啟動；有了進度紀錄，重啟後從中斷處接著跑，
不重做也不重複收費。寫入一列和存進度之間若剛好中斷，那一列會重複一次，這是剩下的空隙。

在平台上以按事件計費執行時，`page-audited` 沒有定價就拒絕開始：平台不認得的事件不會被收費，
整批稽核會白做而且看不出來。

## 限制與已知風險

- 每頁以瀏覽器身分抓一次，每站另抓一次 `robots.txt` 和 sitemap。
- 私有位址的阻擋分三層：輸入的主機名稱先轉成實際送出的形式再檢查；每次 HTTP 請求（含每一次轉址、
  `audit.py` 自己發的請求）送出前，用實際送出的主機名稱再查一次；所有連線（HTTP 用戶端與
  Chromium）都由本機過濾代理建立，代理查完位址後自己連到查過的那個 IP，所以轉址、iframe、
  WebSocket、彈出視窗與 DNS rebinding 都在同一個點擋下。WebRTC 的 UDP 不經過 HTTP 代理，
  走代理時另外關掉（Chromium 旗標加上移除 `RTCPeerConnection`）。主文件被帶到非公開位址、
  瀏覽器停在自己的錯誤頁，或主文件是 4xx／5xx 時，整份渲染結果丟棄。
- 買家就是選網址的人，所以「回應只進到買家自己的輸出」不構成放行理由。這是整體審查指出的，
  HTTP 用戶端因此也改走代理。
- 純 HTTP（非 HTTPS）的請求經過代理時會帶 `Connection: close`，和直接連線有這一點差別；
  HTTPS 是原封不動的通道。
- 沒有驗證的部分：Apify 容器內部到底連得到什麼、Chromium 在 HTTP 與 WebRTC 以外的出口
  （WebTransport 測過沒有 UDP 封包繞出去，DoH 沒測）、NAT64 位址段。
- 失敗的頁面不收費，所以惡意的輸入可以讓執行白花時間。每頁的時間額度把它限制在每站十幾到
  二十幾分鐘；最後一道是 Apify Console 的執行逾時。
- Dockerfile 在本機只做語法檢查；實際建置由 Apify 在上架時執行。
- Apify 的資料中心 IP 可能被目標站的 CDN 另眼相看，實測結果會和住宅 IP 不同。README 要寫明。

## 由我決定的事項（主官可以改）

- 程式放公開 repo，沿用 Apache-2.0，和 `agensi/` 一致。
- Actor 名稱 `aeo-technical-audit`，標題「SEO & AI-Readiness Technical Audit」。
- 嚴重度門檻（上表）與渲染落差的 0.5、0.9。
- `rawAuditKey` 一律寫入，不另設開關。

## 留給實作者

各模組的內部結構、英文訊息的確切措辭、測試 fixture 的內容。
