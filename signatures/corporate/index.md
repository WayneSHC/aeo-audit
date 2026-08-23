# 企業貢獻者記錄（Corporate CLA）

公開、可稽核的簽署記錄。條文見 [CORPORATE-CLA.md](https://github.com/WayneSHC/aeo-audit/blob/main/CORPORATE-CLA.md)。

簽署文件本身不放在這裡——裡面有公司地址與聯絡人。這份索引只記錄「誰簽了、何時簽的、涵蓋哪些 GitHub 帳號」。

新增一列請開 PR 到本分支（`cla-signatures`），流程見 CORPORATE-CLA.md 的〈How to sign〉。

| 公司 | 簽署日期 | 涵蓋的 GitHub 帳號 | 備註 |
| --- | --- | --- | --- |
| _目前沒有企業貢獻者_ | | | |

## 為什麼個人簽名檔裡看不到這些帳號

CLA 機器人對企業貢獻者是走 workflow 的 `allowlist`（跳過檢查），不是寫進 `signatures/version1/cla.json`。所以涵蓋範圍要對照兩處：這份索引，以及 `.github/workflows/cla.yml` 的 `allowlist` 欄位。
