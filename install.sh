#!/usr/bin/env bash
# donts 설치·업데이트. 기존 금지 목록(donts.md)은 절대 덮어쓰지 않는다.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
CLAUDE="$HOME/.claude"
BACKUP="$CLAUDE/donts-backup/$(date +%Y%m%d-%H%M%S)"

mkdir -p "$CLAUDE/skills" "$CLAUDE/rules"

# 내용이 다른 기존 파일은 덮어쓰기 전에 백업한다.
install_file() {
  local from="$SRC/$1" to="$CLAUDE/$1"
  if [ -f "$to" ] && ! cmp -s "$from" "$to"; then
    mkdir -p "$BACKUP/$(dirname "$1")"
    cp "$to" "$BACKUP/$1"
    echo "백업: $BACKUP/$1"
  fi
  mkdir -p "$(dirname "$to")"
  cp "$from" "$to"
}

install_file skills/donts/SKILL.md
install_file skills/donts/doctor.md
install_file skills/donts/scripts/doctor.py
install_file rules/donts-policy.md

LIST="$CLAUDE/rules/donts.md"
if [ -e "$LIST" ]; then
  echo "유지: $LIST (기존 금지 목록)"
else
  cat > "$LIST" <<'LISTEOF'
<!-- donts: 항상 로드되어야 함. 스킬이나 필요할 때만 로드되는 방식으로 옮기지 말 것 -->
<!-- next-id: 1 -->
이 목록의 항목은 모든 작업에서 반드시 지킬 것

LISTEOF
  echo "생성: $LIST (빈 금지 목록)"
fi

echo "설치 완료. Claude Code를 새로 시작한 뒤 /donts list 를 실행해 보세요."
