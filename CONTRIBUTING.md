# 貢獻指南

歡迎。這份文件說明怎麼參與、以及送 PR 前要知道的兩件事。

## 一、先簽 CLA

第一次開 PR 時，機器人會請你在 PR 留言區貼一行字：

```
I have read the CLA Document and I hereby sign the CLA
```

簽一次即可，之後不會再問。完整條文與中文摘要見 [CLA.md](CLA.md)。

若檢查狀態沒有跟著更新，在 PR 留言 `recheck` 可以讓機器人重跑一次。

**為什麼要求這個。** 這個專案採 open core：開源版做一次性稽核，商業版做持續監測，商業版的收入用來支撐開源版的維護。程式碼會在兩邊流動，CLA 第 2 條的轉授權權利就是讓這件事在法律上成立。

事後補簽在實務上不可能——貢獻者會換信箱、會失聯，只要有一個人聯絡不上，那段程式碼就永遠卡住。所以必須在一開始就講清楚。

你保留自己的著作權，這份協議沒有要求讓與。

不想簽也沒關係：開 issue、回報 bug、提供測試案例、指出方法論的錯誤，這些都不需要簽署，而且同樣有價值。

**以公司名義貢獻的話**，上面那行留言不夠。程式碼是職務上完成的話著作權屬於公司，員工個人簽署不具效力。這種情況請走 [CORPORATE-CLA.md](CORPORATE-CLA.md)：由有簽署權的人簽一次，列出授權的 GitHub 帳號，之後那些帳號送 PR 就不會再被機器人攔。

## 二、最需要的貢獻

### 1. AI 爬蟲清單的更正

`skills/aeo-technical-audit/data/ai-bots.json` 是這個工具最需要持續維護的資料。Bot 的名稱與用途變動頻繁，過期的清單會安靜地產出錯誤結論。

送更正時請附上**官方文件連結**，並特別注意 `purpose` 欄位：

- `retrieval` — 引擎回答問題時即時抓取或維護檢索索引。擋掉會讓品牌從 AI 答案消失。
- `training` — 抓取語料供模型訓練。擋掉**不影響**現有的 AI 可見度。

分類錯誤是這份資料唯一真正嚴重的錯誤，它會讓工具建議客戶「開放 GPTBot 以提升 AI 可見度」——那是錯的。官方說明本身模糊的 bot（例如 Amazonbot），請在 `note` 標明不確定，不要為了讓表格整齊而硬歸類。

官方文件說某個 bot 可能不遵守 robots.txt 時，加上 `"robots_txt": "may_ignore"`；robots.txt 沒點名它時會改照另一個 bot 的規則（例如 Applebot 照 Googlebot），加上 `"robots_fallback"`。兩者都只在官方明講時才加，說明見 `references/ai-bots.md`。

更新後請一併改 `list_reviewed` 日期。

### 2. 引擎轉接層的修復

`skills/aeo-visibility-check/scripts/measure.py` 裡的 `ask_perplexity` / `ask_openai` / `ask_gemini`。各家 API 介面變動頻繁，壞掉時請開 issue 附上完整錯誤訊息與回應內容（**記得先移除 API key**）。

每個轉接函式都刻意壓縮成回傳統一的 `{answer, citations}`，修一格不會波及其他引擎。請維持這個形狀。

### 3. 方法論的質疑

這是最有價值的一類。如果你認為某個閾值、某個判定條件、某個統計方式有問題，請開 issue 說明理由。

方法論可稽核是這個專案唯一的差異化。指出錯誤不是找碴，是在守護它。

## 三、送 PR 前必讀的一條規則

> **任何會變成報告數字的邏輯，都必須放在 `scripts/` 裡，不能放進 SKILL.md 的敘述。**

SKILL.md 負責告訴模型跑什麼、怎麼解讀、怎麼排優先序。計算一律交給腳本。

理由：這個工具對外宣稱「報告裡每個數字都能指回一段可讀的程式碼」。如果 skill 版用 prompt 自己算一套、CLI 版用腳本算另一套，兩邊數字會漂移。那一刻這個專案就沒有存在理由了。

同樣地，**不要在 SKILL.md 裡寫「大約」「估計」的數值判斷**。要嘛量測，要嘛明說未知。

## 四、程式碼慣例

- Python 3.10+，腳本用 PEP 723 內嵌相依（`uv run --script` 可直接執行，使用者不需建虛擬環境）。
- 相依愈少愈好。`build_report.py` 刻意只用標準函式庫，因為報告產生不該有任何安裝門檻。
- **降級優於失敗。** Playwright 裝不起來、API key 沒設、CrUX 沒資料——這些情況下要標明該項跳過並繼續，不要讓整趟稽核死掉。使用者第一次執行就失敗，就不會有第二次。
- 註解寫**為什麼**，不寫做了什麼。`# 不用 networkidle:帶分析追蹤的網站永遠達不到 idle` 是好註解；`# 導覽到頁面` 不是。
- 中文註解與文件用台灣繁體中文。
- **Agensi 版由 `agensi/build.py` 從同一份程式組裝**,不要另存一份腳本。上架的腳本會被單獨放進暫存檔執行,
  所以 `audit.py` 與 `compute_sov.py` 不能依賴同目錄的其他檔案(bot 清單在組裝時嵌入),
  也不能執行外部程式或讀環境變數——需要這些的功能放在 `audit_extras.py`,只留在 plugin 版。
  組裝時的檢查會擋下違規,`tests/test_agensi_build.py` 會把腳本單獨複製到空目錄實際跑一次。
  `references/` 可以照常用 `[文字](網址)` 連到官方文件,組裝時會轉成純文字;其他寫法的網址會被擋下。
- Agensi 版的 SKILL.md 另寫在 `agensi/<slug>/SKILL.md`(英文、流程不同)。**改了判讀準則,兩邊都要改。**

## 五、跑測試

送 PR 前請在本機跑過。兩支都只用標準函式庫,不需要安裝測試框架。

```bash
python3 tests/validate_data.py          # 資料與 skill 定義的靜態驗證
python3 tests/test_audit.py             # 技術稽核的迴歸測試(不連外部網站)
python3 tests/test_measure.py           # 可見度量測的統計層(引用率、SoV)
python3 tests/test_engines.py           # 引擎回應的解析(用 fixture,不打真的 API)
python3 tests/test_compute_sov.py       # 統計層與平台工具輸出的正規化
python3 tests/test_agensi_build.py      # Agensi 套件組裝,並把腳本單獨拿出來跑
python3 tests/test_audit.py --with-render   # 加測渲染落差,需要 Chromium
```

`test_measure.py` 在 CI 會多跑一輪 `PYTHONHASHSEED=random`,確保競品排名不依賴
hash 走訪順序。動到 `rank_domains()` 或任何用到 `set` 的排序邏輯時,請自己也跑一次:

```bash
PYTHONHASHSEED=random python3 tests/test_measure.py
```

測試打的是 `tests/fixtures/` 的本地伺服器,不連任何外部站點。這是刻意的:
連外的測試會因為網路波動或對方改版而變紅,那種紅燈久了就沒人看。

fixture 伺服器會針對特定 User-Agent 回傳 404 或精簡內容,用來驗證
「差別待遇」與「差別供稿」的偵測。改動 `live_probe()` 時這幾項一定要維持綠燈。

新增偵測邏輯時,請一併在 fixture 裡加上能觸發它的內容,並補上斷言。
沒有測試保護的偵測邏輯,下一個人重構時會安靜地弄壞。

## 六、絕對不要做的事

- **不要讓工具修改目標網站。** 所有對外請求都必須是唯讀 GET。產出建議 diff，由人決定是否套用。
- **不要把 API key 寫進任何檔案、報告或輸出。** 只從環境變數讀。
- **不要新增綜合評分。** 會有人提議加一個 0-100 分的總分，這個提議會被拒絕。無法公開驗證的加權公式會讓整份報告退回黑盒。

## 七、回報 bug

請附上：

1. 執行的完整指令
2. 目標網址（若可公開）
3. 完整錯誤訊息
4. `uv --version` 與 `python3 --version`

如果是稽核結果不符預期，請一併附上輸出的 JSON（**檢查裡面沒有敏感內容再貼**）。
