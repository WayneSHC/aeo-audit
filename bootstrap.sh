#!/usr/bin/env bash
# 首次發布前的一次性設定:把佔位字串換成實際的 GitHub 帳號或 org。
#
# 用法:  ./bootstrap.sh <github-org-or-username>
# 例如:  ./bootstrap.sh waynehuichi

set -euo pipefail

if [ $# -ne 1 ]; then
  echo "用法: $0 <github-org-or-username>" >&2
  echo "例如: $0 waynehuichi" >&2
  exit 1
fi

ORG="$1"
cd "$(dirname "$0")"

# 只比對真正的佔位 URL。文件裡「談論」佔位字串的句子必須原封不動,
# 否則說明會被改成廢話(第一版就踩過這個坑)。
if ! grep -rq "github.com/CHANGEME" --include="*.md" --include="*.json" --include="*.yml" . ; then
  echo "找不到 CHANGEME,看來已經設定過了。"
  exit 0
fi

echo "將把 CHANGEME 替換為: $ORG"
grep -rln "github.com/CHANGEME" --include="*.md" --include="*.json" --include="*.yml" . | while read -r f; do
  # macOS 與 GNU 的 sed -i 語法不同,用暫存檔繞過差異
  sed "s|github.com/CHANGEME|github.com/${ORG}|g" "$f" > "$f.tmp" && mv "$f.tmp" "$f"
  echo "  已更新 $f"
done

# 只檢查真正的佔位字串,說明文件裡提到 CHANGEME 這個詞是正常的
remaining=$(grep -rl "github.com/CHANGEME" --include="*.md" --include="*.json" --include="*.yml" . || true)
if [ -n "$remaining" ]; then
  echo "仍有未替換的佔位字串:" >&2
  echo "$remaining" >&2
  exit 1
fi

cat <<EOF

替換完成。接下來還有三件事要在 GitHub 上做:

  1. Settings → Actions → General → Workflow permissions
     選 "Read and write permissions"
     (不開的話 CLA Assistant 無法建立簽名分支,也無法在 PR 留言)

  2. 到 https://github.com/contributor-assistant/github-action
     確認 workflow 用的 @v2 標籤仍在維護

  3. 用另一個帳號開一個測試 PR,確認 CLA 流程會提示、簽署後轉綠

  詳細步驟見 .github/CLA-SETUP.md
EOF
