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

`action.yml` 宣告的 runtime 是 `node20`，而 GitHub 已經開始淘汰 node20——實跑時 runner 會印
「This workflow is running with Node 24 by default」並改用 Node 24。**實測在 Node 24 下功能正常**，
所以這個風險已經發生過一次而且安全通過了。真正會出事的時間點是上游 API 或 runner 更動到這份
2024 年的 `dist/index.js` 跑不動為止，沒有明確日期。屆時的選項是改用維護中的 fork，或轉去託管版
cla-assistant.io。簽名記錄可以照搬，因為它就是一個 `signatures/version1/cla.json`。

### 3. 開啟 workflow 的寫入權限

Repo Settings → Actions → General → Workflow permissions
→ 選 **Read and write permissions**。

沒開這個，Action 無法建立 `cla-signatures` 分支，也無法在 PR 留言。

### 4. 建立簽名分支（必做，不會自動建立）

上游 README 讓人以為 action 會自己開分支，**它不會**。分支不存在時的錯誤訊息是
`Error occurred when creating the signed contributors file: Branch cla-signatures not found.`，
而且它同時會把 CLA 檢查判成未簽署，讓人誤以為是簽署句貼錯。先手動建好：

```bash
git checkout --orphan cla-signatures
git rm -rf .
mkdir -p signatures/version1
echo '{"signedContributors":[]}' > signatures/version1/cla.json
git add signatures && git commit -m "chore: init CLA signature store"
git push origin cla-signatures
git checkout main
```

### 5. 驗證（已於 2026-08-22 實跑通過）

用另一個 GitHub 帳號開測試 PR，四項全部確認過：

| 驗證項目 | 結果 |
| --- | --- |
| 機器人在 PR 留言要求簽署（自訂中文內容） | 通過 |
| 貼上簽署句之後檢查轉為 success | 通過 |
| `cla-signatures` 分支的 `cla.json` 記錄到該帳號 | 通過 |
| 同一帳號的第二個 PR 不再被詢問 | 通過，且完全沒有留言 |

行為細節，之後看到不用緊張：

- 機器人**不會**另外貼一則「已簽署」，而是**就地改寫原本那則留言**。
- 檢查結果掛在 workflow 自己的 check run（名稱 `CLAAssistant`），不是 commit status。
- 簽名句貼錯或分支沒建好時，兩者的表面症狀一樣，都是「未簽署」。先確認分支存在再懷疑簽名句。

驗證完把測試 PR 關掉即可，簽名記錄留著沒關係。

### 6. 外部貢獻者的 CI 需要手動放行

這不是 CLA 的設定問題，但第一次收到 fork PR 時一定會遇到：GitHub 對首次貢獻者預設
**不自動跑 `pull_request` 觸發的 workflow**，`CI` 會停在 `action_required`，要維護者到
PR 頁面按 **Approve and run**。

CLA 那支不受影響，因為它用 `pull_request_target`，是以本 repo 的身分執行。

## 日常維運

- **`recheck`**：若簽署後狀態沒更新，任何人在 PR 留言 `recheck` 可重跑檢查。
- **修改 CLA 條文**：改條文等於換一份協議，既有簽名不自動延用。做法是把 `path-to-signatures` 換成 `signatures/version2/cla.json`，讓所有人重簽。不要就地改條文卻沿用同一個簽名檔。
## 企業貢獻者（Corporate CLA）

條文已備妥：[`CORPORATE-CLA.md`](../CORPORATE-CLA.md)。改寫自 Apache CCLA v1.0，授權條款與個人版對齊（同樣有 sublicense）。

**這條流程無法自動化，機器人不處理 CCLA。** 收到公司簽署時，維護者要做四件事：

1. **收下簽署文件**，確認簽署人有簽署權（頭銜寫在文件上）。**文件本身不要進 repo**，裡面有公司地址與聯絡人。存在自己的檔案裡。
2. **核對附件 A 的 GitHub 帳號**確實存在，而且拼寫正確。這一步錯了會導致豁免無效，症狀是機器人照樣攔人。
3. **合併對方在 `cla-signatures` 分支的公開記錄 PR**（`signatures/corporate/index.md`）。這是可稽核的部分：誰簽了、何時簽的、涵蓋哪些帳號，全部公開；文件內容不公開。
4. **把帳號加進 `cla.yml` 的 `allowlist`**：

   ```yaml
   allowlist: bot*,dependabot[bot],alice-at-acme,bob-at-acme
   ```

   `allowlist` 支援 `*` 萬用字元，但**不要**用 `*acme*` 這種模式去涵蓋一家公司——GitHub 帳號名稱和雇主沒有任何關聯，這樣寫會意外豁免無關的人。逐個列出。

第 4 步沒做的話，前三步等於白做：公司簽了，員工還是會被機器人攔。這是最容易漏的一步。

**員工離職時**要從 `allowlist` 移除。離職前送的貢獻仍然有效（CCLA 第 8 條），移除只是防止之後以公司名義繼續貢獻。

### 已知限制

`allowlist` 是「跳過檢查」，不是「記錄為已簽署」。也就是說 `cla-signatures` 分支的 `cla.json` 裡**不會**出現這些帳號，簽名記錄只存在於你手上的文件與 `signatures/corporate/index.md`。要稽核涵蓋範圍時，兩個地方都要看。這是上游 action 的設計，改不了。

## 已知限制

`CLA.md` 未經律師審閱。它改寫自 Apache 基金會的 ICLA v2.0（業界標準且廣泛使用），核心的轉授權條款足以支撐 open core 模式。但若這個專案的商業規模變得重要，應該在那之前取得法律意見。
