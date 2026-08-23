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

這次調整是基於邏輯推理,**尚未經過觸發率實測驗證**。跑完評測後應回頭確認
邊界是否真的變清楚,以及是否引入了新的漏觸發。

## 修改題組時

題組是量尺。改題目就等於換尺,新舊分數不能直接比較。
要加題請開新版本並記錄原因,不要就地增刪。

## 這套評測的已知偏誤(重要)

`run_loop.py` 不是把 skill 真的裝起來測,而是把描述包成 `.claude/commands/`
底下的 slash command,再看模型會不會去叫它。模型主動叫 slash command 的傾向,
和它使用已安裝 skill 的傾向**差距很大**。

2026-08-22 的實測數據:

| 量測方式 | 正面案例觸發率 |
|---|---|
| run_loop 評測管線 | 17% – 42% |
| 真正安裝後用 `claude -p` 實測 | 4/5 |

負面案例在真實安裝下也表現正確:「幫我寫一份 robots.txt」「next.js 改 SSR」
「semrush 關鍵字排名」都正確地沒有觸發,而品牌提及的問題正確路由到
`aeo-visibility-check`——這代表兩個 skill 的邊界指引有效。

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
而且**`claude auth status` 仍然會回報 `loggedIn: true`**——它不驗證 token。
遇到這個狀況跑 `claude setup-token` 重新取得。

另外要注意觸發本身具非決定性:同一題不同次執行結果可能不同
(JSON-LD 那題就出現過),單次結果不足以下結論。
