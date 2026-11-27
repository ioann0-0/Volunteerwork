"""One command: `python -m reqcheck <requirements file> <report file>`."""
from __future__ import annotations

import argparse
import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

from . import __version__
from .checks import CheckResult, coverage_findings, run_item_checks, run_set_checks, to_json, verify
from .llm import LLM, LLMConfig, LLMError
from .reader import read_document
from .report import render
from .rules import run as run_rules
from .segmenter import segment


def load_env(path: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines; real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def agent_version() -> str:
    root = Path(__file__).resolve().parent.parent
    try:
        sha = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", "reqcheck"],
                               capture_output=True, text=True, timeout=5).stdout.strip()
        tag = subprocess.run(["git", "-C", str(root), "describe", "--tags", "--exact-match"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        sha = dirty = tag = ""
    ver = f"reqcheck {__version__}"
    if sha:
        ver += f", коммит {sha}" + (f", тег {tag}" if tag else "") + (" (+ незакоммиченные правки)" if dirty else "")
    return ver


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m reqcheck",
                                 description="Проверка документа требований по ISO/IEC/IEEE 29148 и IEEE 830.")
    ap.add_argument("input", help="файл требований: PDF, DOCX, MD или TXT")
    ap.add_argument("output", help="куда записать отчёт (.md); рядом ляжет .json с сырыми данными")
    ap.add_argument("--provider", help="gemini | openai | ollama | mock (по умолчанию — из .env)")
    ap.add_argument("--model", help="модель (по умолчанию — из .env)")
    ap.add_argument("--no-cache", action="store_true", help="не брать ответы модели из кэша")
    ap.add_argument("--env", default=".env", help="файл с настройками (по умолчанию .env)")
    args = ap.parse_args(argv)

    load_env(Path(args.env))
    try:
        cfg = LLMConfig.from_env(args.provider, args.model)
    except LLMError as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 2
    cfg.use_cache = not args.no_cache
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    llm = LLM(cfg, log_dir=out.parent / (out.stem + "_raw"))

    print(f"1/5 Чтение: {args.input}")
    doc = read_document(args.input)
    print("2/5 Нарезка на требования")
    items = segment(doc)
    reqs = sum(i.kind == "requirement" for i in items)
    print(f"    {reqs} требований, {len(items) - reqs} служебных пунктов")
    if reqs == 0:
        print("Ошибка: в документе не найдено ни одного требования", file=sys.stderr)
        return 3
    try:
        print(f"3/5 Проверка каждого требования ({llm.name})")
        item_f, ok = run_item_checks(llm, doc, items)
        print("4/5 Проверка набора целиком")
        coverage: list[dict] = []
        set_f = run_set_checks(llm, doc, items, coverage)
    except LLMError as e:
        print(f"Ошибка модели: {e}", file=sys.stderr)
        return 4
    cov_f = coverage_findings(doc, items, coverage)
    findings, dropped = verify(doc, items, item_f + set_f + cov_f + run_rules(items))
    res = CheckResult(items=items, findings=findings, ok=ok, dropped=dropped, coverage=coverage)
    print(f"5/5 Отчёт: {len(findings)} нарушений, {len(dropped)} отброшено (цитата не найдена)")
    run_date = dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    out.write_text(render(doc, res, run_date=run_date, model=llm.name, version=agent_version(),
                          calls=llm.calls, cached=llm.cached), encoding="utf-8")
    out.with_suffix(".json").write_text(to_json(res), encoding="utf-8")
    print(f"Готово: {out} (+ {out.with_suffix('.json').name})")
    return 0
