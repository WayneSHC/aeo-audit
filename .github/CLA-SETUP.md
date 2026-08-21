# CLA 啟用步驟（維護者用）

**必須在 repo 公開之前完成。** 收到第一個外部 PR 之後才補，等於要逐一聯絡每位既有貢獻者重新簽署，實務上做不到。

## 為什麼選這個方案

`contributor-assistant/github-action` 把簽名記錄存在**你自己的 repo 分支**裡，不依賴任何外部服務。相較於 cla-assistant.io 的託管版本，這個做法對單人維護的專案更合適：沒有第三方帳號要管、沒有服務下線風險、簽名資料完全在你手上。

## 步驟

### 1. 修正文件連結

`.github/workflows/cla.yml` 裡有兩處 `CHANGEME`，換成實際的 GitHub org 或帳號：

```bash
sed -i '' 's|CHANGEME|你的-github-帳號|g' .github/workflows/cla.yml
```

`.claude-plugin/plugin.json` 的 `homepage` 與 `README.md` 的 clone 網址也有同樣的佔位字串，一併處理。

### 2. 確認 Action 版本

workflow 用的是 `@v2` 這個移動式主版本標籤。首次啟用時請到
`https://github.com/contributor-assistant/github-action` 確認該標籤仍在維護；
若專案已改用固定版號，請釘到具體版本以免上游變更打斷流程。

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
