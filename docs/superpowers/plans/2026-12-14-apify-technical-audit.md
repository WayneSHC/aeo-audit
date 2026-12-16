# Apify 技術稽核 Actor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 `aeo-technical-audit` 包成可上架 Apify 的 Actor：多網址輸入、每頁一列英文結論、補上基本頁面 SEO 檢查、按 `page-audited` 與 `ai-crawler-check` 兩個事件計費。

**Architecture:** 平鋪的純 Python 模組放在 `apify/technical-audit/src/`，量測仍由 skill 的 `audit.py` 負責；Actor 只加頁面 SEO 量測、sitemap 取頁、英文結論對照。Apify SDK 只出現在 `main.py`。`apify/build.py` 把 Actor 目錄和 skill 的腳本組裝到 `dist/apify/technical-audit/`。

**Tech Stack:** Python 3.11+、httpx、protego、beautifulsoup4、Playwright（沿用 `render_probe.py`）、Apify SDK for Python。測試只用標準函式庫，沿用 repo 的 `Checker` 寫法。

**Spec:** `docs/superpowers/specs/2026-12-14-apify-technical-audit-design.md`

> 執行中的變更（細節見 spec 的「計費」與「限制與已知風險」）：計費改為兩個事件；本機放行由 `--allow-private` 改為逐一點名的 `--allow-host`；執行流程與計費規則放在 `src/actor_run.py`，`main.py` 只負責接上 SDK；另外新增 `netguard.py` 與 `egress_proxy.py`。

## Global Constraints

- `audit.py` 只新增欄位，現有欄位與 `schema_version` 不變；`tests/test_audit.py`、`tests/test_agensi_build.py` 必須全綠。
- `skills/aeo-visibility-check/` 一律不動。
- Actor 輸出的 `message` 一律英文，不含中日韓文字；不出現 guarantee、compliant、certified、ranking boost。
- 不給綜合分數。
- `onpage.py`、`sitemap.py`、`findings.py`、`actor_input.py` 只用標準函式庫。
- 只有 `main.py` 可以 `import apify`。
- 不 push、不上架、不建帳號。

## Review Focus

1. 目標網址回的不是 HTML（PDF、圖片、空內容）：該頁輸出一列帶 `error` 或可讀結論，不中斷整批。→ Task 6
2. sitemap 列出別的主機、上千個網址、或是 gzip 炸彈：只取同主機、最多 N 個、解壓上限 5 MB。→ Task 4
3. 起始網址轉址到別的主機（http→https、裸網域→www）：canonical 的自我參照以最終網址判斷。→ Task 3、Task 6
4. 買家花費上限中途用完：停止，不再輸出也不再計費。→ Task 7
5. 輸入型別錯誤（`urls` 不是陣列、整數欄位給布林或字串）：英文錯誤訊息，Actor 以失敗結束。→ Task 2

---

### Task 1: `audit.py` 實測結果加上 `reason_code`

**Files:** Modify `skills/aeo-technical-audit/scripts/audit.py`（`probe_once`、`live_probe`、`audit`）；Test `tests/test_audit.py`

**Interfaces:** Produces `bots[i].live.reason_code`，值域：`ok`、`http_block`、`challenge_page`、`server_error`、`network_error`、`differential_status`、`differential_size`、`intermittent`、`skipped`、`declared_disallowed`。

- [ ] Step 1：在 `tests/test_audit.py` 現有的原因檢查旁各加一條：
  `PerplexityBot → "declared_disallowed"`、`Perplexity-User → "differential_status"`、
  `DuckAssistBot → "differential_size"`、`Amazonbot → "intermittent"`、一個放行的 bot → `"ok"`、
  `--skip-probe` 那一輪的任一 bot → `"skipped"`。
- [ ] Step 2：Run `python3 tests/test_audit.py`。Expected：新增的 6 條失敗（`KeyError` 或值不符），其餘通過。
- [ ] Step 3：在三個函式的每個回傳字典加 `reason_code`；混合結果覆寫為 `intermittent`。
- [ ] Step 4：Run `python3 tests/test_audit.py && python3 tests/test_agensi_build.py`。Expected：全部通過。
- [ ] Step 5：Commit `feat(audit): 實測結果加上機器可讀的 reason_code`

### Task 2: 輸入驗證 `actor_input.py`

**Files:** Create `apify/technical-audit/src/actor_input.py`、`tests/test_apify_actor.py`

**Interfaces:** Produces
`normalise_url(value: str, allow_private: bool = False) -> str`、
`normalise_input(raw: dict, allow_private: bool = False) -> dict`，回傳鍵：
`urls`、`max_pages_per_site`、`check_ai_crawlers`、`probe_confirmations`、`render_check`、`timeout_secs`。
常數 `LIMITS = {"maxPagesPerSite": (1, 50, 1), "probeConfirmations": (1, 5, 3), "timeoutSecs": (5, 60, 25)}`（最小、最大、預設）、`MAX_URLS = 100`。錯誤一律 `ValueError`，英文訊息。

- [ ] Step 1：寫測試：
  `normalise_input({"urls": ["example.com"]})` → `urls == ["https://example.com"]`，其餘為預設值 `1, True, 3, True, 25`；
  `"https://a.com/x#frag"` → 去掉 fragment；重複網址只留一個；
  `ftp://a.com`、`"localhost"`、`"http://127.0.0.1"`、`"http://10.0.0.5"`、`"http://169.254.169.254"`、`"http://[::1]"`、`"foo.internal"` → `ValueError`；`allow_private=True` 時 `http://127.0.0.1:8000/` 通過；
  `urls` 為 `[]`、字串、超過 100 個 → `ValueError`；
  `maxPagesPerSite` 為 `0`、`51`、`True`、`"3"` → `ValueError`；`renderCheck` 為 `"yes"` → `ValueError`。
- [ ] Step 2：Run `python3 tests/test_apify_actor.py`。Expected：FAIL（模組不存在）。
- [ ] Step 3：實作。
- [ ] Step 4：Run 同上。Expected：通過。
- [ ] Step 5：Commit `feat(apify): Actor 輸入驗證`

### Task 3: 頁面 SEO 量測 `onpage.py`

**Files:** Create `apify/technical-audit/src/onpage.py`；Test `tests/test_apify_actor.py`

**Interfaces:** Produces
`analyze(html: str, *, url: str, status: int, headers: list[tuple[str, str]], redirect_chain: list[str]) -> dict`，鍵：
`status, final_url, redirect_count, https, title, title_count, title_length, meta_description, meta_description_count, meta_description_length, robots_meta, x_robots_tag, noindex, nofollow, canonicals, canonical, canonical_status, h1, h1_count, html_lang, hreflang, hreflang_has_x_default, hreflang_self_reference, viewport, open_graph, images, images_missing_alt`。
`canonical_status` ∈ `self | other | missing | conflicting`。用 `html.parser.HTMLParser`。

- [ ] Step 1：寫測試（內嵌 HTML 字串）：
  完整頁面 → `title == "Blue Widgets"`、`title_length == 12`、`canonical_status == "self"`、`h1_count == 1`、`html_lang == "en"`、`viewport is True`、`noindex is False`；
  `<svg><title>icon</title></svg>` 不算標題；
  相對 canonical `/page` 以 `url` 解析；`https://a.com` 與 `https://a.com/` 視為相同；指向別頁 → `other`；兩個不同 canonical → `conflicting`；
  `<meta name="robots" content="NOINDEX, follow">` → `noindex True`；header `X-Robots-Tag: googlebot: noindex` → `noindex True`；`content="none"` → `noindex` 與 `nofollow` 皆 `True`；
  兩個 `<h1>`、沒有 `<title>`、沒有 description；
  hreflang 有 `en`、`x-default` 且含自身 → 兩個旗標皆 `True`；缺自身 → `hreflang_self_reference False`；
  三張圖其中一張沒有 `alt` 屬性、一張 `alt=""` → `images == 3`、`images_missing_alt == 1`；
  `redirect_chain` 兩筆 → `redirect_count == 2`；
  空字串 HTML 不丟例外。
- [ ] Step 2–4：先看它失敗，實作，再跑到通過（指令同 Task 2）。
- [ ] Step 5：Commit `feat(apify): 頁面 SEO 量測`

### Task 4: sitemap 取頁 `sitemap.py`

**Files:** Create `apify/technical-audit/src/sitemap.py`；Test `tests/test_apify_actor.py`

**Interfaces:** Produces
`sitemaps_from_robots(robots_body: str | None) -> list[str]`、
`decode_body(data: bytes, limit: int = MAX_BYTES) -> str`、
`parse_sitemap(text: str) -> tuple[str, list[str]]`（`"urlset" | "index" | "unknown"`）、
`discover_pages(fetch, origin: str, robots_body: str | None, limit: int) -> dict`，
`fetch: Callable[[str], tuple[int | None, bytes]]`，回傳鍵 `sitemap_url, source, status, url_count, pages`。
常數 `MAX_BYTES = 5_000_000`、`MAX_CHILD_SITEMAPS = 3`。`<loc>` 用正規表示式取，不用 XML 解析器。

- [ ] Step 1：寫測試（假的 `fetch`）：
  robots 內 `Sitemap:`（大小寫不拘、兩行）→ 兩個網址；
  urlset 三個 `<loc>`（一個含 `&amp;`）→ 反跳脫後三個；
  sitemap index → 依序抓前 3 個子 sitemap，第 4 個不抓；
  別的主機的網址被濾掉；`limit=2` 只回兩個但 `url_count` 是同主機總數；
  robots 沒寫時改抓 `/sitemap.xml`，`source == "default"`；404 → `sitemap_url None`、`pages == []`；
  gzip 內容可解；解壓後超過 `limit` 的部分被截斷而不是全部展開；
  `fetch` 回 `(None, b"")` 不丟例外。
- [ ] Step 2–4：同上。
- [ ] Step 5：Commit `feat(apify): 從 sitemap 取頁`

### Task 5: 英文結論對照 `findings.py`

**Files:** Create `apify/technical-audit/src/findings.py`；Test `tests/test_apify_actor.py`

**Interfaces:**
Consumes `audit.audit()` 的結果字典（含 Task 1 的 `reason_code`）、Task 3 的 facts、Task 4 的 `discover_pages` 結果。
Produces
`page_findings(raw: dict, facts: dict | None, *, render_requested: bool) -> list[dict]`、
`site_findings(raw: dict, sitemap_info: dict | None, *, ai_check_requested: bool) -> list[dict]`、
`build_row(url: str, raw: dict, facts: dict | None, sitemap_info: dict | None, *, is_site_entry: bool, render_requested: bool, ai_check_requested: bool) -> dict`、
`error_row(url: str, message: str) -> dict`。
每筆 finding：`{"check", "severity", "message", "evidence"}`；`severity` ∈ `issue | warning | info | pass | not_measured`。
常數 `RENDER_ISSUE_BELOW = 0.5`、`RENDER_WARNING_BELOW = 0.9`。檢查代號與嚴重度規則照 spec 的表。

- [ ] Step 1：寫測試（手寫符合 schema 的 `raw`）：
  健康頁面 → `issueCount == 0`，每個頁面層級的檢查代號各出現一次；
  `noindex` → `indexing.robots_meta` 為 `issue`，`indexable is False`；
  `static_content.state == "empty"` 且 `likely_js_shell` → `content.static_main` 為 `issue`；
  `sentence_coverage` 0.4 → `issue`、0.8 → `warning`、0.95 → `pass`；`render_requested=False` → `not_measured`；
  高影響檢索型 bot `reason_code == "http_block"` → `site.ai_crawlers_live` 為 `issue`，`aiBotsBlocked` 含該 UA；訓練型 bot 被擋 → 不升級為 `issue`；`intermittent` → `warning` 且證據含 `blocked_samples`/`samples`；
  `is_site_entry=False` → 沒有任何 `site.*` finding，`aiBotsBlocked is None`；
  所有 `message` 不含 `[　-鿿＀-￯]`；
  `error_row` → `error` 有值、`findings == []`、`issueCount is None`。
- [ ] Step 2–4：同上。
- [ ] Step 5：Commit `feat(apify): 量測結果對照成英文結論`

### Task 6: 執行流程 `runner.py`、`actor_extras.py`

**Files:** Create `apify/technical-audit/src/runner.py`、`apify/technical-audit/src/actor_extras.py`；Test `tests/test_apify_actor.py`

**Interfaces:**
Consumes Task 2–5 的函式、`audit.audit(url, timeout, skip_render, skip_probe, crux_key, confirm)`、`audit.BROWSER_UA`。
Produces
`actor_extras.Extras(render_script: Path)`，方法 `run_render_probe(url, timeout) -> dict`、`fetch_crux(url, api_key, timeout) -> dict`（回傳形狀同 `audit_extras`，訊息英文）；
`runner.audit_site(start_url: str, cfg: dict) -> Iterator[tuple[dict, dict | None]]`（列、原始稽核結果）；
CLI `runner.py URL [URL ...] [--max-pages N] [--no-ai-check] [--confirm N] [--no-render] [--timeout S] [--allow-host 127.0.0.1]`，每列一行 JSON 印到 stdout。檔頭帶 uv script 相依宣告（httpx、protego、beautifulsoup4）。
頁面 SEO 的 HTML 最多讀 5 MB；`Content-Type` 不是 HTML 時該頁輸出 `error_row`。

- [ ] Step 1：寫整合測試：自帶 handler（沿用 `tests/fixtures/`，另外動態回 `/sitemap.xml`、`/robots.txt` 含 `Sitemap:`、`/file.pdf` 回 `application/pdf`、`/moved` 轉址到 `/index.html`），以
  `uv run --script runner.py <base>/index.html --max-pages 3 --confirm 1 --no-render --allow-host 127.0.0.1` 執行：
  輸出 3 列；第 1 列 `isSiteEntry True` 且有 `site.ai_crawlers_live`，其餘兩列沒有 `site.*`；第 1 列 `aiBotsBlocked` 含 `Perplexity-User`；
  起始網址給 `/file.pdf` → 1 列、`error` 有值；
  起始網址給 `/moved` → `finalUrl` 以 `/index.html` 結尾、`redirectCount == 1`；
  不給 `--allow-host 127.0.0.1` → 結束碼 2，stderr 是英文錯誤。
- [ ] Step 2–4：同上（這一步的測試要能綁本機連接埠）。
- [ ] Step 5：Commit `feat(apify): Actor 執行流程與不需 Apify 的 CLI`

### Task 7: Actor 進入點、設定檔、組裝與 CI

**Files:** Create `apify/technical-audit/src/main.py`、`.actor/actor.json`、`.actor/input_schema.json`、`.actor/dataset_schema.json`、`Dockerfile`、`requirements.txt`、`README.md`（皆在 `apify/technical-audit/`）、`apify/build.py`；Modify `.github/workflows/ci.yml`、`README.md`、`README.en.md`（各加一行指向 Actor 目錄）；Test `tests/test_apify_actor.py`

**Interfaces:**
Consumes Task 2、Task 6。
Produces `apify/build.py`：`build(out_dir: Path) -> list[str]`（回傳相對路徑清單），CLI `python3 apify/build.py [-o DIR]`，預設輸出 `dist/apify/technical-audit/`。
`main.py`：`async def main()`；每頁 `Actor.set_value(f"raw-{n:04d}", raw)` 後以 `page-audited` 計費輸出；錯誤列不計費；達花費上限即停止。阻塞的稽核以 `asyncio.to_thread` 執行。

- [ ] Step 1：寫測試：
  `build(tmp)` 後存在 `.actor/actor.json`、`.actor/input_schema.json`、`Dockerfile`、`requirements.txt`、`README.md`、`LICENSE`、`data/ai-bots.json`、`src/main.py`、`src/audit.py`、`src/render_probe.py`，且不含 `audit_extras.py`、`__pycache__`；
  `src/audit.py` 與 skill 的原檔位元組相同；
  三個 JSON 檔可解析；`input_schema.json` 的 `properties` 鍵集合等於 `{"urls", "maxPagesPerSite", "checkAiCrawlers", "probeConfirmations", "renderCheck", "timeoutSecs"}`，各整數欄位的 `minimum`/`maximum`/`default` 等於 `actor_input.LIMITS`；
  `README.md` 不含中日韓文字，也不含 guarantee、compliant、certified；
  只有 `main.py` 含 `import apify` 或 `from apify`。
- [ ] Step 2：Run。Expected：FAIL。
- [ ] Step 3：實作全部檔案；CI 加 `python3 tests/test_apify_actor.py`。
- [ ] Step 4：Run `python3 tests/test_apify_actor.py`，再跑全部既有測試。Expected：全部通過。
- [ ] Step 5：本機端到端：`python3 apify/build.py -o <tmp>`，在 `<tmp>` 以 `uv run --with apify --with httpx --with protego --with beautifulsoup4 python src/main.py` 執行，環境變數 `ACTOR_TEST_PAY_PER_EVENT=true`、`AEO_ACTOR_ALLOW_HOSTS=127.0.0.1`，輸入指向本機 fixture 伺服器、`maxPagesPerSite: 2`、`renderCheck: false`、`probeConfirmations: 1`。Expected：資料集 2 列、`raw-0000` 與 `raw-0001` 存在、charging log 有 2 筆 `page-audited` 與 1 筆 `ai-crawler-check`。
- [ ] Step 6：`docker build --check apify/technical-audit`（只做語法檢查；Docker 沒在跑就記為未驗證）。
- [ ] Step 7：Commit `feat(apify): Actor 進入點、設定檔與組裝腳本`
