# 觸發率評測題組

用來測 SKILL.md 的 `description` 會不會在該觸發的時候觸發、在不該觸發的時候安靜。
描述是 skill 唯一的觸發依據,寫得再好的內容,不觸發就等於不存在。

每個檔案 20 題,正負各半。負面題目刻意設計成**近似案例**——
和 skill 共用關鍵字但實際上需要別的東西。明顯無關的題目測不出任何事。

兩個 skill 的題組互為對方的負面案例(例如可見度量測的題目,
在技術稽核的題組裡標為 `should_trigger: false`),用來檢查兩者的邊界是否清楚。

## 執行

需要可用的 `claude` CLI 登入狀態。

```bash
cd ~/.claude/skills/skill-creator
python3 -m scripts.run_loop \
  --eval-set <本目錄>/eval-technical-audit.json \
  --skill-path <專案>/skills/aeo-technical-audit \
  --model claude-opus-5 --max-iterations 5 --runs-per-query 3
```

輸出的 `best_description` 依 held-out 測試分數挑選,避免對訓練題過擬合。

## descriptions-baseline.json

記錄每次調整 `description` 的前後版本。第一次調整(2026-08-19)是修正兩個 skill
的觸發邊界重疊——原本兩份描述都出現「AI 可見度」,但一個查的是網站抓不抓得到、
另一個查的是品牌被不被引用。重疊會讓模型的選擇不穩定,而且選錯的代價不對稱:
誤選可見度量測會要求使用者提供 API key,但他可能只想做零設定的技術體檢。

這次調整當時是基於邏輯推理,沒有實測依據。**2026-08-23 已用 `probe_triggers.py`
全量驗證完畢**:兩個 skill 各 10/10 正面、0 誤觸發,跨 skill 路由正確,
邊界修正確實有效。詳見下方「2026-08-23 全量結果」。

## 修改題組時

題組是量尺。改題目就等於換尺,新舊分數不能直接比較。
要加題請開新版本並記錄原因,不要就地增刪。

## 這套評測的已知偏誤(重要)

`run_loop.py` 不是把 skill 真的裝起來測,而是把描述包成 `.claude/commands/`
底下的 slash command,再看模型會不會去叫它。模型主動叫 slash command 的傾向,
和它使用已安裝 skill 的傾向**差距很大**。

實測數據:

| 量測方式 | 正面案例觸發率 |
|---|---|
| run_loop 評測管線 | 17% – 42% |
| 真正安裝後用 `claude -p` 實測(2026-08-23,全 40 題) | **20/20** |

負面案例在真實安裝下同樣是 20/20 全對,細節見下方全量結果。

**結論:run_loop 的絕對數字不可用於判斷描述好壞,只有同一批描述之間的
相對比較勉強有參考價值。要驗證觸發行為,請把 skill 真的裝起來後用 `claude -p` 實測,
並從 stream-json 抓 `"skill"` 欄位確認被呼叫的是哪一個。**

## 正確的量測方式:probe_triggers.py

上面那個方法已經寫成腳本,直接跑就好:

```bash
python3 evals/probe_triggers.py
```

它會把 `eval-*.json` 的 40 題全部跑過,輸出每題的實際觸發結果與 recall / precision,
並存一份 `probe-result.json`。三個設計重點:

- **關掉所有會做事的工具**(`Bash`、`WebFetch`、`Read` 等)。我們量的是「有沒有決定要用
  這個 skill」,不是「跑完一次稽核」——不關掉的話每一題都會真的去抓網站,慢且沒必要。
- **名稱取 `:` 之後那一段**。裝成 plugin 之後 skill 名稱會帶命名空間
  (`aeo-audit:aeo-technical-audit`),只比對完整字串會全部判成沒觸發。
- **只比對 `input.skill` 欄位,不是「有沒有叫 Skill 工具」**。早期版本只檢查
  `"name":"Skill"`,量到的是「有沒有叫任何 skill」而不是「叫了哪一個」,
  會把「正確路由到另一個 skill」誤判成成功。

**前置條件:`claude -p` 要能認證。**它走的是 keychain 裡的 OAuth token,和互動式
session 不是同一條路徑。token 過期時會收到 `401 OAuth access token has been revoked`,
而且**`claude auth status` 仍然會回報 `loggedIn: true`**——它不驗證 token,不要相信它,
以實際跑一次的結果為準。修復方式是 `claude auth login`;`claude setup-token` **不會**
更新 keychain,它產生的是要自己設進環境變數的長期 token。

## 2026-08-23 全量結果

40 題(兩個 skill 各 20 題,正負各半),真實 plugin 安裝下:

| Skill | recall | 誤觸發 | precision |
|---|---|---|---|
| `aeo-technical-audit` | 10/10 | 0 | 100% |
| `aeo-visibility-check` | 10/10 | 0 | 100% |

跨 skill 路由也正確:品牌提及的問題落到 `aeo-visibility-check`,
robots.txt 與 JSON-LD 的問題落到 `aeo-technical-audit`。

**一個已知的輕微過度觸發**:「幫我寫一份 FAQ 頁面的內容,希望寫成 AI 比較容易直接引用的
形式」會叫起 `aeo-technical-audit`,但那是內容撰寫、手上沒有網址,不符合該 skill 自己寫的
判斷準則。危害很低(skill 會反問網址),而為了修它去動 description 有可能賠掉現在的 recall,
所以**維持現狀**。要改的話必須重跑這 40 題確認沒有退步。

## 為什麼失敗的 run 不能計分

第一版腳本沒有把執行失敗的 run 排除,結果是這樣:

- 失敗的 run 一定回傳空的 skill 清單。
- 空清單和「正確地沒有觸發」在資料上長得**完全一樣**。
- 於是每一筆失敗的負面案例都被記成答對,負面正確率憑空變高。

第一次跑的時候 20 題裡有 13 題因為併發撞到暫時性錯誤而失敗,產出的
「recall 70% / 負面全對」完全不可信——單獨重跑那幾題,每一題都正常觸發。

現在的版本會重試三次,失敗的一律標成 `ERR` 並排除計分,失敗比例超過兩成會另外警告。
**看到報告先看有沒有失敗筆數,再看數字。**

## 觸發具非決定性

同一題不同次執行結果可能不同。兩次全量之間就有案例翻轉(例如 playwright 爬蟲那題,
一次叫了其他 skill、一次完全沒叫)。單次結果不足以判斷描述好壞,
要下結論請跑完整批並重複至少兩輪。
