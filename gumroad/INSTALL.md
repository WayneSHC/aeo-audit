# 安裝說明 / Installation

這個壓縮檔裡是 aeo-audit 的 Claude Code 外掛，內容和 GitHub 上的開源版相同：
https://github.com/WayneSHC/aeo-audit

## Claude Code

1. 解壓縮，會得到一個 `aeo-audit` 資料夾。先把它放到固定的位置，再做下一步。
2. 在終端機切到 `aeo-audit` 資料夾的上一層，執行：

   ```bash
   claude plugin marketplace add ./aeo-audit
   ```

   ```bash
   claude plugin install aeo-audit@aeo-audit
   ```

3. 開一個新的 Claude Code session。已經開著的 session 執行 `/reload-plugins`。
4. 確認裝好了，應該會列出 `Skills (2)`：

   ```bash
   claude plugin details aeo-audit
   ```

5. 直接用中文說，例如：「幫我看看 example.com 在 AI 搜尋裡的表現」。

## 不用 AI agent

兩支量測腳本都能直接當命令列工具用，步驟見 `README.md` 第一節。

## 需求

- Python 3.10 以上，建議裝 uv。
- 技術稽核（aeo-technical-audit）不需要 API key。
- 可見度量測（aeo-visibility-check）要自備 OpenAI、Perplexity 或 Gemini 其中一家的 API key，開跑前會先估算費用、等你確認。
- 渲染比對要 Chromium（約 150 MB），不裝也能跑其他檢查。

## English

1. Unzip. You get an `aeo-audit` folder. Move it somewhere permanent first.
2. From the folder that contains it, run `claude plugin marketplace add ./aeo-audit`, then `claude plugin install aeo-audit@aeo-audit`.
3. Start a new Claude Code session, or run `/reload-plugins` in an open one.
4. `claude plugin details aeo-audit` should list `Skills (2)`.

Requirements: Python 3.10+ (uv recommended). The technical audit needs no API keys. The visibility check needs one OpenAI, Perplexity or Gemini key and shows the estimated cost before it runs. Reports are in Traditional Chinese.
