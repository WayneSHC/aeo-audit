# 台灣在地題組與來源分類 設計

日期：2026-12-12　狀態：主官已核准（甲方案）

## 目的

把 aeo-visibility-check 用在台灣在地服務業的診斷：給代理商轉售的白牌報告需要
(1) 帶地點意圖的繁中題組，(2) 看得出 AI 引用的是 PTT、Dcard、Google 地圖還是新聞媒體。
現有 Share of Voice 只列網域排名，看不出來源類型。

重複抽樣不在範圍內：`measure.py` 已對每題每引擎採樣 n 次，`summarize()` 已輸出次數與標準差。

## 目標

1. 兩個行業的繁中題組：室內裝修、補習班。
2. 每個樣本標出引用來源的類別，摘要層給「n 次回答中有幾次引用到該類」。
3. 列出未分類網域，讓分類表可以持續補。

## 不做

- 不改 `measure.py` 的流程，不加題組模板功能。
- 不打真的 API，不發版（v0.1.2 仍等真實引擎 fixture）。
- 不依網址路徑分類：Gemini 只給網域，路徑規則會讓不同引擎的同一個來源分到不同類。

## 反目標

- 分類邏輯出現第二份實作（例如報告撰寫時由 agent 判斷類別）。報告上的數字必須全部由 `compute_sov.py` 算出。
- 完整題組進入公開 repo。

## 做法（已選：甲）

| 做法 | 取捨 | 結果 |
| --- | --- | --- |
| 甲：分類表寫成 `compute_sov.py` 的常數 | Agensi 版把每支腳本單獨放進空目錄執行，常數不需改打包；每個分類都能指回同一段程式碼 | 採用 |
| 乙：另存資料檔，`agensi/build.py` 嵌入 | 與 `ai-bots.json` 一致、方便外部貢獻；要多一段嵌入程式與測試 | 未採用 |
| 丙：由 agent 在寫報告時判斷 | 違反「方法論只有一份實作」 | 排除 |

## 設計

### 題組

- 公開範例：`skills/aeo-visibility-check/queries/tw-interior-design.example.txt`、`tw-cram-school.example.txt`，各 5 題，以具體地點示範。
- 完整版：`private/query-sets/tw-interior-design.v1.txt`、`tw-cram-school.v1.txt`，各約 40 題，地點以 `{地區}` 佔位。`.gitignore` 加入 `private/`。
- 配置：品類詞約 40%、問題詞約 35%、價格與流程約 25%。品牌詞與比較詞需要客戶與競品名稱，依客戶另加。
- 執行前替換 `{地區}`，替換後的檔案即該客戶的量尺，要存檔。

### 來源分類（`compute_sov.py`）

- 類別 id 與標籤：`brand` 品牌官網、`forum` 論壇與問答、`social` 社群、`video` 影音、`maps` 地圖與商家、`news` 新聞媒體、`blog` 部落格、`vertical` 行業平台、`reference` 百科、`government` 政府與學術機構、`unclassified` 未分類。
- 比對：沿用 `domain_matches()`（同網域或子網域）。品牌網域最先比對；其餘取最長的相符項目，確保結果與表的順序無關。每個網域只出現在一個類別，由測試保證。
- `google.com` 不分類：搜尋與地圖在網域層分不開。`maps.google.com`、`maps.app.goo.gl`、`g.page` 歸 `maps`。
- 只分類 `cited_domains`，不分類本文連結，與 Share of Voice 同一口徑。
- 樣本：`score_answer()` 加 `cited_source_categories`（不重複、依類別固定順序）。
- 摘要：`summarize()` 加 `source_category_samples`，所有類別都列出、沒有的記 0，分母是 `usable_samples`。舊樣本沒有這個欄位時當成空清單。
- 整份文件：`build_document()` 加 `source_category_labels`、`overall_source_categories`（`usable_samples` 與各類次數）、`overall_unclassified_domains`（前 15 名，以樣本數計）。
- `schema_version` 維持 1：只新增欄位，不改既有欄位。

### 文件

- `SKILL.md` 判讀原則加「來源類別」一段。
- `references/query-design.md` 加「在地垂直題組」一節。

## 交給實作者決定

- 分類表的具體網域清單，以確定存在的台灣網域為限，不確定的不放。
- 測試案例的細節。
