# 一頁診斷摘要與兩輪重現性檢查 實作計畫

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 新增 `compare_runs.py`(兩輪重現性判定)與 `build_summary.py`(一頁 HTML 摘要),並把容忍範圍寫進方法論。

**Architecture:** 兩支純標準函式庫腳本,放在 `skills/aeo-visibility-check/scripts/`,以 `sys.path.insert` 匯入同目錄的 `compute_sov`。次數一律經 `compute_sov.summarize()` 重算。`build_summary` 從 `compare_runs` 匯入 `engine_totals`。

**Tech Stack:** Python 3.10+ 標準函式庫;測試沿用 repo 的 `Checker` 慣例(不用 pytest)。

**Spec:** `docs/superpowers/specs/2026-12-12-summary-reproducibility-design.md`

## Global Constraints

- 只用標準函式庫,不連網路,不讀環境變數。
- `compute_sov.py` 不改。
- 輸出文字一律台灣繁體中文。
- 數字只來自 `compute_sov` 或 `compare_runs.engine_totals()`。
- 排序要確定性,不受 `PYTHONHASHSEED` 影響。

## Review Focus

1. 兩輪中某引擎全部失敗(usable 0):應判無法判定,整體不通過,不能崩潰或除以零。
2. 舊版量測結果(summary 沒有 cited_samples):`engine_totals` 從樣本重算,不應出錯。
3. 只有粉專的店家(品牌網域 `example.invalid`):摘要不應寫「引用你的網站 0/N」,要寫沒有官網、未量。
4. 截圖檔名含特殊字元或副檔名不支援:前者要正確跳脫,後者要明確報錯(退出碼 2),不能產出壞掉的 HTML。
5. 店名、網域、說明文字含 `<`、`&`:HTML 必須跳脫。

---

### Task 1: compare_runs.py

**Files:** Create `skills/aeo-visibility-check/scripts/compare_runs.py`;Test `tests/test_compare_runs.py`

**Interfaces — Produces:**
- `MAX_GAP_HOURS = 24`;門檻原為 `Z_LIMIT = 1.96`,最終審查後改為 `FAMILY_ALPHA = 0.05` 與 `z_limit(tests: int) -> float`(Bonferroni),見 spec
- `engine_totals(doc: dict) -> dict[str, dict]`:引擎名排序;值為 `{"usable_samples", "mentioned_samples", "cited_samples"}`
- `two_proportion_z(k1: int, n1: int, k2: int, n2: int) -> float`:n 任一為 0 時 `ValueError`
- `compare(doc_a: dict, doc_b: dict) -> dict`:`{"comparable": bool, "reasons": [str], "gap_hours": float|None, "engines_only_in_one": [str], "engines": {engine: {"mention": m, "citation": m}}, "reproducible": bool}`,其中 `m = {"a": [k, n], "b": [k, n], "z": float|None, "within": bool|None}`
- `main(argv) -> int`:`compare_runs.py A.json B.json [--out result.json]`;0 通過、1 不通過或無法判定、2 不可比較或輸入錯誤

- [ ] Step 1: 寫失敗測試:totals 加總(含全失敗格、舊格式);z 值(0/120 vs 3/120 ≈ 1.743 在範圍內、0/120 vs 5/120 ≈ 2.26 超出、p 為 0 時 0、n 為 0 時 ValueError);compare 的可比較條件(題組不同、採樣次數不同、品牌不同、間隔 25 小時、時間缺漏各給 reason);引擎只在一輪;某引擎 usable 0 → within None、reproducible False;CLI 退出碼 0/1/2 與 `--out`。
- [ ] Step 2: 跑 `python3 tests/test_compare_runs.py`,預期因檔案不存在而失敗。
- [ ] Step 3: 實作。
- [ ] Step 4: 跑測試(含 `PYTHONHASHSEED=random`),預期全過。

### Task 2: build_summary.py

**Files:** Create `skills/aeo-visibility-check/scripts/build_summary.py`;Test `tests/test_build_summary.py`

**Interfaces — Consumes:** `compare_runs.engine_totals`;`compute_sov.classify_domain`、`SOURCE_CATEGORY_LABELS`、`domain_matches`
**Produces:**
- `summary_data(doc: dict, name: str | None = None, top: int = 5) -> dict`:`{"name", "date", "queries", "samples_per_cell", "engines": [{"engine", "usable", "mentioned", "cited"}], "has_website": bool, "top_domains": [{"domain", "category", "label", "samples"}], "all_usable": int, "categories": [{"key", "label", "samples"}], "caveat"}`
- `parse_image_arg(arg: str) -> tuple[Path, str]`:`路徑::說明` 拆開
- `image_data_uri(path: Path) -> str`:不支援的副檔名 `ValueError`
- `render(data: dict, images: list[tuple[str, str]], cta: str) -> str`
- `main(argv) -> int`:`build_summary.py IN.json [-o OUT.html] [--name 店名] [--image 路徑[::說明]]... [--cta 文字]`

- [ ] Step 1: 寫失敗測試:summary_data 的每個欄位(品牌網域排除、子網域也排除、類別排除 brand/unclassified 與 0、排序、分母、`.invalid` → has_website False、name 預設與覆寫、date 取 measured_at 前 10 字);render 跳脫 `<`、`&`;沒有官網時出現「沒有官網」且不出現「引用你的網站 0/」;圖片 data URI 與不支援副檔名;CLI 預設輸出檔名、`--image` 不支援時退出碼 2。
- [ ] Step 2: 跑測試,預期失敗。
- [ ] Step 3: 實作(樣式參考 `aeo-technical-audit/scripts/build_report.py`,加 `@page A4` 列印樣式)。
- [ ] Step 4: 跑測試(含隨機種子),預期全過。

### Task 3: 文件、CI、.gitignore

**Files:** Modify `skills/aeo-visibility-check/SKILL.md`、`README.md`、`.github/workflows/ci.yml`、`.gitignore`

- [ ] SKILL.md:「判讀原則」加「兩輪重現性:量尺穩不穩」(容忍範圍全文、怎麼跑、不是趨勢比較);「報告怎麼寫」加一頁摘要的用法;「這個 skill 不做的事」註明兩輪檢查不屬趨勢比較。
- [ ] README:可見度量測段落後加兩支腳本的指令。
- [ ] CI:加 `test_compare_runs.py`、`test_build_summary.py`,後者另跑 `PYTHONHASHSEED=random`。
- [ ] `.gitignore`:加 `aeo-visibility-*.html`。
- [ ] 跑 CI 全部指令,預期全過。
