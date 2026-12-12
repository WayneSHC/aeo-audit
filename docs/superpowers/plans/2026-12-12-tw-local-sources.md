# 台灣在地題組與來源分類 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 讓 aeo-visibility-check 能標出 AI 引用來源的類別，並提供兩個台灣在地行業的題組。

**Architecture:** 分類表與分類函式寫在 `compute_sov.py`（plugin 版與 Agensi 版共用的統計層），`score_answer()` 逐樣本標類別，`summarize()` 與 `build_document()` 彙總次數。題組是純文字檔，公開範例進 repo，完整版放在被忽略的 `private/`。

**Tech Stack:** Python 3.10+ 標準函式庫；測試為自製 Checker（`python3 tests/test_compute_sov.py`）。

**Spec:** `docs/superpowers/specs/2026-12-12-tw-local-sources-design.md`

## Global Constraints

- `compute_sov.py` 只用標準函式庫，不連網路，不讀環境變數，單獨放進空目錄要能執行。
- 方法論只有一份實作：分類只在 `compute_sov.py`。
- `schema_version` 維持 1，只新增欄位。
- 不打真的 API，不發版；commit 等主官指示。
- 文件用台灣繁體中文，中英數字間半形空格，全形標點。

## Review Focus

1. 品牌網域剛好是某分類網域的子網域（例：`mybrand.pixnet.net`）→ 應歸 `brand`，不歸 `blog`。
2. 舊版 JSON 的樣本沒有 `cited_source_categories` → `summarize()` 不報錯，各類記 0。
3. 失敗樣本 → 不進分母，也不計入任何類別。
4. Gemini 的 `citation_domains` 退回 title（不是網域的字串）→ 歸 `unclassified`，不報錯。
5. 同一份資料不同 `PYTHONHASHSEED` → 類別順序與未分類排名一致。

---

### Task 1: 來源分類（統計層）

**Files:**
- Modify: `skills/aeo-visibility-check/scripts/compute_sov.py`
- Test: `tests/test_compute_sov.py`（新增 `check_source_categories`，加進 `main()`）

**Interfaces:**
- Produces:
  - `SOURCE_CATEGORY_LABELS: dict[str, str]`，依序 `brand, forum, social, video, maps, news, blog, vertical, reference, government, unclassified`。
  - `SOURCE_CATEGORY_DOMAINS: dict[str, tuple[str, ...]]`，鍵為 `brand` 與 `unclassified` 以外的類別。
  - `classify_domain(domain: str, brands: list[str]) -> str`：品牌優先；其餘取最長相符項目；都不符回 `unclassified`。
  - `score_answer()` 回傳多 `cited_source_categories: list[str]`（不重複，依 `SOURCE_CATEGORY_LABELS` 順序）。
  - `summarize()` 回傳多 `source_category_samples: dict[str, int]`（全部類別，含 0）。
  - `build_document()` 輸出多 `source_category_labels`、`overall_source_categories: {"usable_samples": int, "samples": dict[str, int]}`、`overall_unclassified_domains: list[[domain, samples]]`（前 15 名，用 `rank_domains`）。

- [ ] **Step 1: 寫失敗測試 `check_source_categories(c, m)`**，斷言：
  - `classify_domain("ptt.cc", [])` 為 `forum`；`"tw.news.yahoo.com"` 為 `news`；`"google.com"` 為 `unclassified`；`"maps.google.com"` 為 `maps`。
  - `classify_domain("mybrand.pixnet.net", ["mybrand.pixnet.net"])` 為 `brand`。
  - 分類表內沒有任何網域出現在兩個類別。
  - `score_answer("x", ["https://www.ptt.cc/a", "https://www.dcard.tw/f/x", "https://example.com/"], "example.com", [])["cited_source_categories"] == ["brand", "forum"]`。
  - `score_answer` 帶 `citation_domains=["Some Title", "youtube.com"]` 時為 `["video", "unclassified"]`（依標籤順序）。
  - `summarize([...兩筆論壇樣本, 一筆無此欄位的舊樣本, 一筆 error])` 的 `source_category_samples["forum"] == 2`、`["video"] == 0`、`usable_samples == 3`。
  - `build_document()` 的 `overall_source_categories["usable_samples"]` 等於所有可用樣本數；`overall_unclassified_domains` 含未分類網域且不含品牌與已分類網域。

- [ ] **Step 2: 執行 `python3 tests/test_compute_sov.py`**，預期新項目 FAIL（`classify_domain` 不存在）。

- [ ] **Step 3: 實作上述介面**。網域清單只放確定存在的台灣網域。

- [ ] **Step 4: 執行 `python3 tests/test_compute_sov.py`、`python3 tests/test_measure.py`、`PYTHONHASHSEED=random python3 tests/test_measure.py`**，預期全部通過。

### Task 2: 在地題組

**Files:**
- Create: `skills/aeo-visibility-check/queries/tw-interior-design.example.txt`、`skills/aeo-visibility-check/queries/tw-cram-school.example.txt`（各 5 題，具體地點）
- Create（不進版控）: `private/query-sets/tw-interior-design.v1.txt`、`private/query-sets/tw-cram-school.v1.txt`（各約 40 題，`{地區}` 佔位，檔頭寫版本與日期）
- Modify: `.gitignore`（加 `private/`）

- [ ] **Step 1: 寫檔**。配置：品類約 40%、問題約 35%、價格與流程約 25%；用真人會打的句子。
- [ ] **Step 2: 驗證** `git check-ignore private/query-sets/tw-cram-school.v1.txt` 有輸出；`git status --porcelain` 不含 `private/`。

### Task 3: 文件

**Files:**
- Modify: `skills/aeo-visibility-check/SKILL.md`（判讀原則加「來源類別」）
- Modify: `skills/aeo-visibility-check/references/query-design.md`（加「在地垂直題組」）

- [ ] **Step 1: 寫文件**。
- [ ] **Step 2: 執行 `python3 tests/validate_data.py`**，預期通過（含 skill 定義與金鑰掃描）。

### Task 4: 全部驗證

- [ ] **Step 1: 依序執行 CI 的全部指令**：`validate_data.py`、`test_audit.py`、`test_measure.py`（含隨機種子）、`test_engines.py`、`test_compute_sov.py`、`test_agensi_build.py`。預期全部通過。
