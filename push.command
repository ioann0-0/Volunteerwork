#!/bin/zsh
# Коммит отчёта и пуш на GitHub (без нового прогона).
REPO_URL="https://github.com/ioann0-0/Volunteerwork.git"
cd "$(dirname "$0")" || exit 1
git rm -q --cached .env 2>/dev/null
if git ls-files | grep -qx ".env"; then echo ".env в индексе — стоп"; exit 1; fi
git add -A
git commit -q -m "Отчёт агента по docs/requirements.pdf (коммит агента f43d0f5)" || true
git remote get-url origin >/dev/null 2>&1 || git remote add origin "$REPO_URL"
git branch -M main
git push -u origin main && echo "=== ГОТОВО: $REPO_URL ===" || echo "=== ПУШ НЕ ПРОШЁЛ: войдите в GitHub под ioann0-0 и запустите снова ==="
