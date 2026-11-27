#!/bin/zsh
# Прогон по выданному docs/requirements.md -> reports/report_requirements_md.md, коммит и пуш.
cd "$(dirname "$0")" || exit 1
source .venv/bin/activate || exit 1
grep -qx "reqcheck_demo.mp4" .gitignore || echo "reqcheck_demo.mp4" >> .gitignore
git rm -q --cached reqcheck_demo.mp4 2>/dev/null
python -m reqcheck docs/requirements.md reports/report_requirements_md.md || { echo "Прогон не удался"; exit 1; }
git rm -q --cached .env 2>/dev/null
if git ls-files | grep -qx ".env"; then echo ".env в индексе — стоп"; exit 1; fi
git add -A
git commit -q -m "Отчёт агента по выданному docs/requirements.md" || true
git push && echo "=== ГОТОВО ===" || echo "=== ПУШ НЕ ПРОШЁЛ ==="
