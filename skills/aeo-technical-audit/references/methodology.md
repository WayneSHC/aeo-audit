# 量測方法與已知限制

這份文件的用途是:客戶質疑任何一個數字時,能指著它說明結論怎麼來的。
公開已知限制不是示弱,是這個工具唯一的差異化——同類產品都是黑盒。

## 為什麼不給綜合分數

一個沒有公開權重、無法下鑽到原始證據的 0-100 分,客戶第一次質疑就會失去信任。
而且合成分數會誘使人優化分數而非優化實質。

本工具的替代方案:分項訊號 + 依嚴重度排序的問題清單。
每個訊號都標明依據與量測方式,可直接對照 `scripts/audit.py` 中的對應函式。

## 各指標的計算方式

### 爬蟲可達性

兩層獨立量測,結論分開呈現。

- **宣告層**:`protego` 解析 robots.txt,對目標網址逐一 `can_fetch(url, ua)`。
  robots.txt 不存在時依標準視為放行,`basis` 標為 `no-robots-txt`。
  robots.txt 沒點名某個 bot、卻點名了它會改照的另一個 bot 時(資料的 `robots_fallback`,
  目前只有 Applebot 照 Googlebot),改用那個 bot 的規則判,並在 `declared_via` 標明。
- **實測層**:帶該 bot 的 User-Agent(附加 `+aeo-audit` 識別後綴)發唯讀 GET,
  與瀏覽器 UA 的基準回應對照。判為封鎖的條件:
  - HTTP 401 / 403 / 429
  - 回應前 4000 字元含 CDN 挑戰頁特徵字串
  - 基準為 200 而此 bot 非 200(差別待遇)
  - 基準大於 2000 bytes 而此 bot 內容量低於基準的 40%(疑似差別供稿)

#### 為什麼每個 bot 要探測多次

**CDN 的 bot 管理是機率性的,不是規則式的。** 2026-08-24 對 `openai.com` 實測:
同一個 User-Agent、同一個網址,間隔 5 秒發四次,得到 `403 / 200 / 200 / 403`。
這不是速率限制——連發八次不間隔反而全部 200,所以「放慢速度」不能解決。

單次探測等於把擲硬幣的結果寫進報告。當時跑三輪,20 個 bot 裡有 5 個判定翻轉。

現在每個 bot 探測 `--confirm` 次(預設 3),**對稱抽樣**,輸出:

| 欄位 | 意義 |
| --- | --- |
| `samples` | 探測次數 N |
| `blocked_samples` | 判為封鎖的次數 k |
| `blocked` | `True`(k = N)、`False`(k = 0)、`None`(0 < k < N,間歇) |
| `consistent` | k 是否為 0 或 N |

早期版本只在首測判為封鎖時複驗,想省請求。**那是錯的**:「放行」變成單一樣本,
偏誤留在最危險的方向(誤報為通過),實測仍有 6 個 bot 在輪次間翻轉。改為對稱抽樣後,
翻轉幾乎只發生在「封鎖 ↔ 間歇」之間,不再出現「封鎖 ↔ 放行」。

**讀報告時看比例,不要看類別。** 機率性現象無法用有限樣本消成是非題:
k = N 與 k < N 只差一個樣本,類別必然在邊界翻面,但 k/N 本身是穩定的。
實測 `openai.com` 三輪,檢索型「完全未觀察到阻擋」的數量是 0/10、0/10、1/10,
而各 bot 的比例穩定落在 2/3 至 3/3。

**代價**:請求數為 bot 數 × N。`--confirm 1` 可換取速度,但那等於接受判定不可重現,
不足以拿來對客戶下結論。

**其他限制**:只跑單一網址。地理封鎖需要多地點量測才能確認。
宣告層已封鎖時不再實測,以免無謂打擾對方伺服器。例外是官方說可能不理會 robots.txt 的 bot
(資料的 `robots_txt: may_ignore`):robots.txt 擋不住它們,所以照樣實測,判定只看實測層。

### 靜態主內容(空殼偵測)

`main_chars` 是靜態 HTML 去除 boilerplate 後主內容的字元數,**無條件量測,不需要 Playwright**。

| 區間 | 判定 |
| --- | --- |
| < 200 字元 | `empty` — 主內容極少;是不是爬蟲讀不到的空殼,看 `likely_js_shell` |
| < 500 字元 | `thin` — 偏少,需確認 |
| 其餘 | `ok` |

**為什麼要獨立成一項**:原本只有渲染落差會抓到 CSR 空殼,而那項需要 Chromium。
2026-08-24 對 `104.com.tw`(純 Vue CSR)實跑時用了 `--skip-render`,靜態主內容 0 字元、
可見文字只有一句「請開啟 JavaScript」,報告卻在首頁大字寫「檢索型 Bot 放行 6/10」。
一個對所有 AI 爬蟲 100% 隱形的站拿到了綠燈。

**「可達」和「讀得到東西」是兩件事**,狀態碼 200 只證明前者。最嚴重的失敗模式不該
掛在可選相依上。

門檻的校準依據(2026-08-24,八個真實網站):有內容的首頁落在 910 至 10591 字元,
純 CSR 空殼為 0 字元。門檻訂在這個分離帶內,寧可漏報也不誤判正常短頁面。

**字數少不等於空殼**。`state` 只看字數;要說內容靠 JavaScript 才出現(CSR 空殼),
另看 `likely_js_shell`。2026-12-06 實跑 `example.com`:主內容 156 字元、頁面沒有任何
`<script>`,舊版卻寫「這通常是 CSR 單頁應用,修法是導入 SSR」。沒有 JavaScript 的頁面
不可能靠 JavaScript 渲染,這是錯誤的診斷。所以字數門檻照舊,另外在靜態 HTML 裡找證據:

| 證據(`js_app_signals`) | 怎麼判 |
| --- | --- |
| `empty-mount:#root` | 常見框架的掛載點(`#root`、`#app`、`#__next`、`#__nuxt`、`#___gatsby`、`#svelte`、`#q-app`、`<app-root>`)存在而且沒有文字 |
| `asks-for-js:noscript` | `<noscript>` 的文字提到 JavaScript |
| `asks-for-js:text` | 主內容裡有「請開啟 JavaScript」「enable JavaScript」這類句子 |
| `script-fills:#app` | inline script 用 `getElementById`、`querySelector` 等取得掛載點或主內容容器(`<main>`、`<article>`),再用 `innerHTML`、`appendChild`、`render` 等寫入 |
| `framework-data:__NEXT_DATA__` | 框架的資料區塊(`__NEXT_DATA__`、`self.__next_f`、`__NUXT__`、`__NUXT_DATA__`、`__sveltekit`、`__remixContext`) |

`likely_js_shell` 為 `true` 的條件:`state` 是 `empty` 或 `thin`、頁面至少有一個可執行的
`<script>`(`script_count`,不含 JSON-LD 與 JSON 資料區塊),而且有前四種證據之一。

`framework-data:` 只列出、不單獨成立:伺服器端渲染的 Next.js、Nuxt 頁面同樣帶著這些資料區塊,
本來就短的 SSR 頁面不能因此被建議導入 SSR。追蹤碼(`createElement` 再 `insertBefore`)、
把年份填進頁尾這類改 DOM 的程式不算證據,因為它們寫入的不是主內容。

**已知限制**:這是從靜態 HTML 推斷,不是量測。打包後的 JavaScript 若自己建立掛載點、
頁面又沒有其他跡象,會判成「沒有證據」而不是空殼(寧可漏報);這種情況要靠渲染比對。

### SSR / CSR 渲染落差

去除 `script`、`style`、`noscript`、`nav`、`header`、`footer`、`aside`、`form`、`svg`,
優先取 `<main>` 或 `<article>`,取不到才退回 `<body>`。
靜態版取自原始 HTML,渲染版取自 Playwright(Chromium)。

輸出兩個數字:

- `static_to_rendered_ratio` — 主內容字元數比例。受頁面長度與版型影響大,僅供參考。
- `sentence_coverage` — **主要判準**。把渲染後的主內容切成句子(長度 ≥ 25 字元),
  計算其中有多少能在靜態 HTML 中找到(以前 50 字元比對)。

用句子而非字元比例,是因為字元比例會被 boilerplate 稀釋,
且無法回答「具體哪段內容 AI 讀不到」這個真正有用的問題。

**已知限制**:
- 句子切分規則對中英文混排與無標點的版型可能失準。
- 渲染等待策略為 `domcontentloaded` → `load` → 額外 settle 2.5 秒。
  刻意不用 `networkidle`:帶分析追蹤或長輪詢的網站永遠達不到 idle。
  逾時時仍取回當下 DOM,部分結果比整個失敗有用。
- settle 時間固定,對特別慢的 SPA 可能低估渲染後內容,亦即**高估**靜態涵蓋率。
  這個方向的偏誤是保守的(不會誇大問題),但要知道它存在。

### 結構化資料

擷取所有 `<script type="application/ld+json">`,逐塊 `json.loads`。
語法錯誤的區塊記入 `parse_errors` 並排除於後續分析——這符合搜尋引擎的實際行為:
語法錯誤的區塊會被整塊忽略,等同不存在。

展平 `@graph` 後統計實體與型別。FAQ 一致性檢查:
取每個 `acceptedAnswer.text` 的前 60 字元(去 HTML 標籤、正規化空白),
檢查是否出現在可見主內容中。

**已知限制**:
- 只做語法與存在性檢查,不做 Schema.org 完整的型別驗證。
- FAQ 一致性用前 60 字元比對,答案改寫過但語意相同時會誤報。
- 未驗證 `sameAs` 指向的網址是否真的可達或真的屬於該品牌。

### Core Web Vitals

優先使用 CrUX field data(真實使用者資料,p75,手機)。
無 API key 或該網址流量不足時直接標示不可用,**不以 Lighthouse 模擬值頂替**——
lab data 與 field data 差距大,混用會誤導。

**這組數字與 AI 可見度沒有直接因果關係**,AI 檢索 bot 不執行互動、不感知版面位移。
報告中獨立呈現,不併入 AEO 判讀。

## 通用限制

- **爬蟲可達性的判定是統計性的,不是確定性的。** 見上方〈為什麼每個 bot 要探測多次〉。
  對 WAF 前置的網站,同一份稽核跑兩次,個別 bot 的判定類別可能不同;比例則穩定。
- **實測只換 User-Agent,不換來源 IP。** 探測從執行稽核的機器發出,不是從各家廠商的官方 IP。
  CDN 若用官方 IP 或反查 DNS 驗證 bot,自稱某個 bot 的探測可能被當成冒充者擋下,真正的 bot 卻放行,
  這時「實測封鎖」是誤報。報告寫到實測封鎖時,要請站方對照 CDN 的 bot 日誌確認。
- 單次執行是一個時間點的快照,不代表趨勢。
- 只稽核指定的單一網址,不做全站爬取。
- 所有請求皆為唯讀 GET,不修改目標站任何狀態。
