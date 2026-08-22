# CLA 啟用步驟（維護者用）

**必須在 repo 公開之前完成。** 收到第一個外部 PR 之後才補，等於要逐一聯絡每位既有貢獻者重新簽署，實務上做不到。

## 為什麼選這個方案

`contributor-assistant/github-action` 把簽名記錄存在**你自己的 repo 分支**裡，不依賴任何外部服務。相較於 cla-assistant.io 的託管版本，這個做法對單人維護的專案更合適：沒有第三方帳號要管、沒有服務下線風險、簽名資料完全在你手上。

## 步驟

### 1. 修正文件連結

repo 裡的 GitHub 網址預設是佔位字串,用專案根目錄的腳本一次替換:

```bash
./bootstrap.sh <你的-github-帳號或-org>
```

它會處理 `README.md`、`.claude-plugin/plugin.json` 與 `.github/workflows/cla.yml`,
並在結束前確認沒有殘留。已經跑過就會直接跳過。

### 2. Action 版本（已確認，不用再查）

上游 `contributor-assistant/github-action` **已封存**，作者公告不再維護，最後一版是
`v2.6.1`（2024-09-26）。而且它**從來沒有 `v2` 這個移動式標籤**，只有具體版號——
照上游 README 抄 `@v2` 會直接失敗（`Unable to resolve action ... unable to find version v2`）。

workflow 現在釘的是 `v2.6.1` 的 commit SHA。維持這個選擇的理由：

- 功能完整可用，runtime 是 `node20`。
- 簽名資料存在**本 repo 的分支**，不依賴上游任何服務，就算上游整個消失也不影響已收集的簽名。
- 封存的 repo 是唯讀的，標籤不可能被改寫，供應鏈風險比一般 action 低。

**唯一的已知期限**：GitHub 淘汰 `node20` runtime 之後這個 action 會失效。屆時的選項是
改用維護中的 fork，或轉去託管版 cla-assistant.io。簽名記錄可以照搬，因為它就是一個
`signatures/version1/cla.json`。

### 3. 開啟 workflow 的寫入權限

Repo Settings → Actions → General → Workflow permissions
→ 選 **Read and write permissions**。

沒開這個，Action 無法建立 `cla-signatures` 分支，也無法在 PR 留言。

### 4. 建立簽名分支

Action 首次執行時會自動建立 `cla-signatures` 分支。若要先建好：

```bash
git checkout --orphan cla-signatures
git rm -rf .
mkdir -p signatures/version1
echo '{"signedContributors":[]}' > signatures/version1/cla.json
git add signatures && git commit -m "chore: init CLA signature store"
git push origin cla-signatures
git checkout main
```

### 5. 驗證

用另一個 GitHub 帳號（或請人幫忙）開一個測試 PR，確認：

- 機器人有留言要求簽署
- 貼上簽署句之後狀態變綠
- `cla-signatures` 分支的 `cla.json` 有記錄到該帳號
- 同一帳號再開第二個 PR 時**不會**再被詢問

驗證完把測試 PR 關掉即可，簽名記錄留著沒關係。

## 日常維運

- **`recheck`**：若簽署後狀態沒更新，任何人在 PR 留言 `recheck` 可重跑檢查。
- **修改 CLA 條文**：改條文等於換一份協議，既有簽名不自動延用。做法是把 `path-to-signatures` 換成 `signatures/version2/cla.json`，讓所有人重簽。不要就地改條文卻沿用同一個簽名檔。
- **企業貢獻者**：若有公司要以組織名義貢獻，現有的 Individual CLA 不夠，需要另外準備 Corporate CLA。目前尚未撰寫，遇到再處理。

## 已知限制

`CLA.md` 未經律師審閱。它改寫自 Apache 基金會的 ICLA v2.0（業界標準且廣泛使用），核心的轉授權條款足以支撐 open core 模式。但若這個專案的商業規模變得重要，應該在那之前取得法律意見。
