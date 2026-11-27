"""Render the report (Markdown, Russian) in exactly the structure the task asks for.

The model only produces findings; the report itself is assembled here, so every section is
always present and every number is counted, not written by the model.
"""
from __future__ import annotations

from collections import Counter

from .checks import CheckResult
from .criteria import ALL, INDIVIDUAL, SEVERITY, SEVERITY_ORDER, Finding
from .reader import Document

SHORT = {"necessary": "Необх.", "implementation_free": "Без реш.", "unambiguous": "Однозн.",
         "complete": "Полн.", "singular": "Един.", "feasible": "Выполн.", "verifiable": "Провер.",
         "correct": "Корр.", "conforming": "Шабл."}
CRITICAL_KINDS = ("verifiable", "set_consistent", "correct", "complete", "set_complete")


def _ids(rids: list[str]) -> str:
    """R-03, R-04, R-05, R-09 -> R-03…R-05, R-09."""
    groups: list[list[str]] = []
    for r in rids:
        prev = groups[-1][-1] if groups else ""
        if (prev and r[:2] == prev[:2] and r[2:].isdigit() and prev[2:].isdigit()
                and int(r[2:]) == int(prev[2:]) + 1):
            groups[-1].append(r)
        else:
            groups.append([r])
    parts = [g[0] if len(g) == 1 else ", ".join(g) if len(g) == 2 else f"{g[0]}…{g[-1]}" for g in groups]
    return ", ".join(parts) or "набор"


def _cut(s: str, n: int = 150) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _esc(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def _show(q: str) -> str:
    """A quote as a reader sees it: no markdown marks or table pipes from the PDF conversion."""
    import re
    q = re.sub(r"\*\*|`", "", q)
    q = re.sub(r"\s*\|\s*", " · ", q).strip(" ·")
    return _cut(q, 160)


def _where(f: Finding) -> str:
    parts = [f"«{_show(q)}» (строка {ln})" for q, ln in zip(f.quotes, f.lines)]
    return "; ".join(parts)


def _finding_md(f: Finding, with_rids: bool = False) -> str:
    rid = f" · {_ids(f.rids)}" if with_rids and f.rids else ""
    src = " · правило" if f.source == "rule" else ""
    return (f"- **[{SEVERITY[f.severity]}] {f.criterion_name}** ({f.reference}{src}){rid}\n"
            f"  - Где: {_where(f)}\n"
            f"  - Проблема: {f.problem}\n"
            f"  - Исправить: {f.fix}")


def render(doc: Document, res: CheckResult, *, run_date: str, model: str, version: str,
           calls: int, cached: int) -> str:
    reqs = [i for i in res.items if i.kind == "requirement"]
    meta = [i for i in res.items if i.kind == "meta"]
    by_rid: dict[str, list[Finding]] = {}
    for f in res.findings:
        if f.scope == "item":
            for r in f.rids:
                by_rid.setdefault(r, []).append(f)
    set_f = sorted([f for f in res.findings if f.scope == "set"], key=lambda f: SEVERITY_ORDER[f.severity])
    sev = Counter(f.severity for f in res.findings)
    with_issues = {r for f in res.findings for r in f.rids if r.startswith("R-")}
    critical = sorted([f for f in res.findings if f.severity == "critical"],
                      key=lambda f: (f.scope != "set", f.rids))
    L: list[str] = []
    a = L.append

    a(f"# Отчёт о проверке требований: «{doc.title}»\n")
    a("Статическое ревью документа требований до разработки по ISO/IEC/IEEE 29148:2018 (п. 5.2.5–5.2.7) "
      "и IEEE Std 830-1998 (п. 4.3). Отчёт сформирован агентом автоматически.\n")

    # 1 ------------------------------------------------------------------ passport
    a("## 1. Паспорт прогона\n")
    a("| Параметр | Значение |\n| :--- | :--- |")
    for k, v in [("Документ", doc.title), ("Файл", f"`{doc.path}` ({doc.fmt})"), ("Дата прогона", run_date),
                 ("Модель", f"`{model}`"), ("Версия агента", f"`{version}`"),
                 ("Критерии", "ISO/IEC/IEEE 29148:2018 п. 5.2.5, 5.2.6, 5.2.7; IEEE Std 830-1998 п. 4.3"),
                 ("Выделено", f"{len(reqs)} требований, {len(meta)} служебных пунктов"),
                 ("Обращений к модели", f"{calls + cached}: новых {calls}, из кэша {cached}"),
                 ("Отброшено замечаний модели", f"{len(res.dropped)} — цитата не найдена в документе")]:
        a(f"| {k} | {_esc(str(v))} |")
    a("")

    # 2 ------------------------------------------------------------------ segmentation
    a("## 2. Как агент нарезал требования\n")
    a("Нарезка детерминированная, без модели: пункт списка, строка таблицы или абзац раздела = одно "
      "требование. Где в документе нет номера, агент присвоил свой и указал место. Пример к правилу "
      "(блок кода) отнесён к пункту перед ним.\n")
    a("| В отчёте | В документе | Строка | Формулировка (цитата) |\n| :--- | :--- | ---: | :--- |")
    for i in reqs:
        a(f"| {i.rid} | {_esc(i.doc_id)} | {i.line} | {_esc(_cut(i.full_text))} |")
    a("")
    if meta:
        a("<details><summary>Служебные пункты (паспорт задачи, чек-лист ревью, согласующие): "
          f"{len(meta)} — проверяются в составе набора</summary>\n")
        a("| В отчёте | В документе | Строка | Текст |\n| :--- | :--- | ---: | :--- |")
        for i in meta:
            a(f"| {i.rid} | {_esc(i.doc_id)} | {i.line} | {_esc(_cut(i.full_text, 110))} |")
        a("\n</details>\n")

    # 3 ------------------------------------------------------------------ each requirement
    a("## 3. Проверка каждого требования\n")
    a("Матрица: ✅ — соответствует, ❌ — найдено нарушение (подробности ниже), · — модель не дала оценки.\n")
    a("| Требование | " + " | ".join(SHORT[c] for c in INDIVIDUAL) + " |")
    a("| :--- |" + " :---: |" * len(INDIVIDUAL))
    for i in reqs:
        bad = {f.criterion for f in by_rid.get(i.rid, [])}
        good = set(res.ok.get(i.rid, []))
        cells = ["❌" if c in bad else "✅" if c in good else "·" for c in INDIVIDUAL]
        a(f"| {i.rid} ({_esc(_cut(i.doc_id, 28))}) | " + " | ".join(cells) + " |")
    a("")
    a("Расшифровка: " + "; ".join(f"{SHORT[k]} — {v[0]} ({v[1]})" for k, v in INDIVIDUAL.items()) + ".\n")
    for i in reqs:
        fs = sorted(by_rid.get(i.rid, []), key=lambda f: SEVERITY_ORDER[f.severity])
        a(f"### {i.rid} · {i.doc_id} (строка {i.line})\n")
        a(f"> {_cut(i.full_text, 400)}\n")
        if fs:
            for f in fs:
                a(_finding_md(f))
        else:
            a("Нарушений по критериям отдельного требования не найдено.")
        a("")

    # 4 ------------------------------------------------------------------ the set
    a("## 4. Проверка всего набора требований\n")
    a("Критерии набора: " + "; ".join(f"{v[0]} ({v[1]})" for k, v in ALL.items() if k.startswith("set_")
                                      or k in ("traceable", "ranked", "modifiable")) + ".\n")
    if set_f:
        for crit in dict.fromkeys(f.criterion for f in set_f):
            a(f"### {ALL.get(crit, (crit,))[0]}\n")
            for f in [x for x in set_f if x.criterion == crit]:
                a(_finding_md(f, with_rids=True))
            a("")
    else:
        a("Нарушений на уровне набора не найдено.\n")

    if res.coverage:
        by = {i.rid: i for i in res.items}
        a("### Трассируемость: функциональные требования → критерии приёмки\n")
        a("| Требование | Проверяется критериями | Не проверено |\n| :--- | :--- | :--- |")
        for c in res.coverage:
            rid = str(c.get("rid", ""))
            if rid not in by:
                continue
            cov = [r for r in (c.get("covered_by") or []) if r in by]
            cov_s = ", ".join(f"{r} ({_cut(by[r].doc_id, 40)})" for r in cov) or "**нет**"
            a(f"| {rid} ({_esc(_cut(by[rid].doc_id, 30))}) | {_esc(cov_s)} | "
              f"{_esc(_cut(str(c.get('missing') or '—'), 220))} |")
        a("")

    # 5 ------------------------------------------------------------------ summary
    a("## 5. Сводка\n")
    a("| Показатель | Значение |\n| :--- | ---: |")
    a(f"| Требований выделено | {len(reqs)} |")
    a(f"| Требований с нарушениями | {len(with_issues)} |")
    a(f"| Нарушений всего | {len(res.findings)} |")
    for s in ("critical", "major", "minor"):
        a(f"| — {SEVERITY[s].lower()} | {sev.get(s, 0)} |")
    a(f"| Нарушений по набору в целом | {len(set_f)} |\n")
    by_crit = Counter(f.criterion for f in res.findings)
    a("| Критерий | Нарушений |\n| :--- | ---: |")
    for c, n in by_crit.most_common():
        a(f"| {ALL.get(c, (c,))[0]} | {n} |")
    a("")
    a("### Критичные дефекты\n")
    if critical:
        for n, f in enumerate(critical, 1):
            a(f"{n}. **{f.criterion_name}** · {_ids(f.rids)} — {f.problem} "
              f"Где: {_where(f)}.")
    else:
        a("Критичных дефектов не найдено.")
    a("")

    # 6 ------------------------------------------------------------------ verdict
    a("## 6. Итог\n")
    if sev.get("critical"):
        a(f"**Начинать разработку и тестирование по этому документу нельзя.** Найдено {sev['critical']} "
          "критичных дефектов: противоречия, непроверяемые или неполные требования. Разработчик и "
          "тестировщик прочтут их по-разному, и результат нельзя будет однозначно принять.\n")
    elif sev.get("major"):
        a("**Начинать можно условно**: критичных дефектов нет, но существенные нужно закрыть до "
          "тестирования, иначе тест-кейсы будут опираться на догадки.\n")
    else:
        a("**Документ готов к разработке и тестированию**: существенных дефектов не найдено.\n")
    top = sorted(res.findings, key=lambda f: (SEVERITY_ORDER[f.severity], f.scope != "set",
                                              f.criterion not in CRITICAL_KINDS))[:7]
    if top:
        a("**Что исправить в первую очередь:**\n")
        for n, f in enumerate(top, 1):
            a(f"{n}. {f.fix} ({_ids(f.rids)}; {f.criterion_name.lower()}; "
              f"{'строка' if len(set(f.lines)) == 1 else 'строки'} "
              f"{', '.join(map(str, dict.fromkeys(f.lines)))})")
    a("")
    return "\n".join(L)
