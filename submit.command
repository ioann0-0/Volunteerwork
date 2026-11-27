#!/bin/zsh
# Всё для сдачи одним двойным кликом: тесты -> коммит -> прогон агента -> коммит отчёта -> пуш на GitHub.
REPO_URL="https://github.com/ioann0-0/Volunteerwork.git"
cd "$(dirname "$0")" || exit 1
source .venv/bin/activate || { echo "Нет .venv: python3 -m venv .venv && pip install -r requirements.txt"; exit 1; }

echo "== 1/5 Тесты"
python -m pytest -q || { echo "Тесты упали — дальше не иду"; exit 1; }

echo "== 2/5 Проверка, что ключ не попадёт в репозиторий"
git rm -q --cached .env 2>/dev/null
if git ls-files | grep -qx ".env"; then echo ".env в индексе — стоп"; exit 1; fi

echo "== 3/5 Коммит кода (до прогона: в паспорт отчёта попадёт этот коммит)"
git add -A
git commit -q -m "Склейка дублей, трассируемость, цитаты через несколько пунктов" || true

echo "== 4/5 Прогон агента"
python -m reqcheck docs/requirements.pdf reports/report.md || { echo "Прогон не удался"; exit 1; }
git add -A
git commit -q -m "Отчёт агента по docs/requirements.pdf" || true

echo "== 5/5 Пуш на GitHub"
git remote get-url origin >/dev/null 2>&1 || git remote add origin "$REPO_URL"
git branch -M main
git push -u origin main || { echo "Пуш не прошёл: проверьте вход в GitHub (git credential / gh auth login)"; exit 1; }

echo
echo "=== ГОТОВО ==="
echo "Отчёт: reports/report.md"
echo "Репозиторий: $REPO_URL"
