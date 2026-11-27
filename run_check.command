#!/bin/zsh
# Тесты, коммит и прогон агента одной командой (двойной клик в Finder).
cd "$(dirname "$0")" || exit 1
source .venv/bin/activate || exit 1
python -m pytest -q || { echo "Тесты упали — прогон не запускаю"; exit 1; }
git add -A
git commit -m "Склейка дублей, трассируемость, цитаты через несколько пунктов" || true
python -m reqcheck docs/requirements.pdf reports/report.md
echo
echo "=== ГОТОВО: отчёт в reports/report.md ==="
