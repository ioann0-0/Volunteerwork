"""Model passes: each requirement against the individual criteria, then the set as a whole.

The model sees the whole document every time (requirements refer to each other, part A to
part B), but is asked about a small batch of requirements per call, answers in strict JSON,
and must quote the document for every defect. Quotes are then verified by `guard.Guard`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .criteria import INDIVIDUAL, SET, SEVERITY_ORDER, Finding
from .guard import Guard
from .llm import LLM
from .reader import Document
from .segmenter import Item

BATCH = 8

SYSTEM = """Ты — ведущий системный аналитик банка. Ты проводишь статическое ревью документа с требованиями
ДО разработки: ищешь дефекты формулировок по ISO/IEC/IEEE 29148:2018 (п. 5.2.5, 5.2.6, 5.2.7) и
IEEE Std 830-1998 (п. 4.3). Ты не исправляешь документ и не придумываешь функциональность.

Жёсткие правила:
1. Каждое замечание опирается на текст документа. Поле quote — ДОСЛОВНЫЙ фрагмент документа
   (5–25 слов), скопированный символ в символ, без перефразирования и без многоточий внутри.
2. Только реальные дефекты, которые помешают однозначно реализовать или протестировать требование.
   Не придирайся к стилю, если смысл однозначен. Не выдумывай отсутствие того, что есть в другом
   разделе документа — сначала проверь весь документ.
3. Одно замечание — один дефект. Не повторяй один дефект под разными критериями.
4. severity: "critical" — противоречие, требование нельзя однозначно реализовать или проверить,
   пропущен ключевой сценарий или ошибка в бизнес-логике; "major" — существенная неполнота или
   неоднозначность, которая приведёт к вопросам разработчиков/тестировщиков; "minor" — оформление.
5. problem — что именно не так и к чему это приведёт (1–2 предложения, конкретно, со ссылкой на
   значения из документа). fix — конкретно, как переписать или что дописать.
6. Язык — русский. Ответ — только JSON по заданной схеме."""


def _doc_block(doc: Document) -> str:
    return f"=== ДОКУМЕНТ «{doc.title}» ===\n{doc.text}\n=== КОНЕЦ ДОКУМЕНТА ==="


def _items_block(items: list[Item]) -> str:
    return "\n".join(f"- {it.rid} (в документе: {it.doc_id}; раздел: {it.section}): {it.full_text}"
                     for it in items)


def _criteria_block(crit: dict) -> str:
    return "\n".join(f"- {k} — {v[0]} ({v[1]}): {v[2]}" for k, v in crit.items())


ITEM_TASK = """Проверь КАЖДОЕ из требований ниже по каждому критерию качества отдельного требования.

Критерии (id — название (ссылка): что проверить):
{criteria}

Требования для проверки:
{items}

Верни JSON:
{{"results": [
  {{"rid": "R-01",
    "ok": ["id критериев, которым требование соответствует"],
    "findings": [{{"criterion": "id критерия", "severity": "critical|major|minor",
                  "quote": "дословная цитата", "problem": "...", "fix": "..."}}]}}
]}}
В results должен быть элемент для каждого rid из списка, даже если findings пустой."""

SET_TASKS = {
    "consistency": """Проверь набор требований ЦЕЛИКОМ на непротиворечивость и корректность.
Ищи: противоречия между требованиями; между правилом и примером / критерием приёмки; между частью A
и дочерней спецификацией (часть B); расхождение единиц, форматов, типов данных, названий компонентов и
терминов; описание, не соответствующее самому методу; несогласованные коды ответов и статусы;
нарушение семантики протокола (например, изменение данных методом чтения); ограничение частоты или
количества («не более одного раза», «максимум») против правила, которое требует действия «независимо
от» истории или «всегда»; разные названия одного компонента или сущности в разных разделах.
Для противоречия приведи ОБЕ стороны: две цитаты из двух мест документа.

Идентификаторы требований (используй в rids):
{items}

Критерии набора:
{criteria}""",
    "completeness": """Проверь набор требований ЦЕЛИКОМ на полноту, трассируемость и границы.
Ищи: сценарии, которые не описаны (граничные значения, ошибки, повторы, отмена/возврат, смена
настроек, выключение функции, неактивные объекты, конкурентные события, порядок событий); что делать
системе в каждом таком случае; функциональные требования без критериев приёмки и критерии приёмки
без требований; недостающие нефункциональные требования (производительность с условиями измерения,
доступность, безопасность и защита данных, логирование, мониторинг); отсутствие схемы отката;
незаполненные разделы, версии, согласующих; ссылки на методы и данные, которые не описаны;
ключ и правила идемпотентности/дедупликации событий; к каким состояниям и типам объектов функция
не применяется (неактивные, заблокированные, в другой валюте) и что тогда происходит.

Дополнительно построй трассируемость: для КАЖДОГО функционального требования (и бизнес-правила)
укажи, какие критерии приёмки его проверяют, и какие его сценарии ничем не проверяются.
Для каждого пропуска цитата — то место документа, к которому относится пропуск (требование или
заголовок раздела), чтобы было ясно, куда дописывать.

Идентификаторы требований (используй в rids):
{items}

Критерии набора:
{criteria}""",
}

SET_SCHEMA = """
Верни JSON:
{"findings": [{"criterion": "id критерия набора или отдельного требования", "severity": "critical|major|minor",
               "rids": ["R-.."], "quotes": ["дословная цитата", "вторая цитата для противоречия"],
               "problem": "...", "fix": "..."}]}
Не больше 15 самых важных замечаний, без повторов."""

COVERAGE_SCHEMA = """
Кроме findings добавь в JSON поле
"coverage": [{"rid": "R-.. функционального требования", "covered_by": ["R-.. критериев приёмки"],
              "missing": "какие сценарии этого требования не проверяет ни один критерий (кратко)"}]"""


@dataclass
class CheckResult:
    items: list[Item]
    findings: list[Finding]
    ok: dict[str, list[str]] = field(default_factory=dict)   # rid -> criteria passed
    coverage: list[dict] = field(default_factory=list)         # functional requirement -> acceptance
    dropped: list[Finding] = field(default_factory=list)      # quotes not found in the document


def _valid_criterion(c: str, scope: str) -> str:
    c = (c or "").strip().lower()
    if c in INDIVIDUAL or c in SET:
        return c
    return "set_consistent" if scope == "set" else "unambiguous"


def _sev(s: str) -> str:
    s = (s or "").lower()
    return s if s in SEVERITY_ORDER else "major"


def run_item_checks(llm: LLM, doc: Document, items: list[Item]) -> tuple[list[Finding], dict[str, list[str]]]:
    reqs = [i for i in items if i.kind == "requirement"]
    findings: list[Finding] = []
    ok: dict[str, list[str]] = {}
    for n in range(0, len(reqs), BATCH):
        batch = reqs[n:n + BATCH]
        print(f"  требования {batch[0].rid}…{batch[-1].rid}")
        data = llm.json(SYSTEM, _doc_block(doc) + "\n\n" + ITEM_TASK.format(
            criteria=_criteria_block(INDIVIDUAL), items=_items_block(batch)), tag=f"items_{n // BATCH + 1:02d}")
        known = {i.rid for i in batch}
        for r in data.get("results", []) or []:
            rid = str(r.get("rid", "")).strip()
            if rid not in known:
                continue
            ok[rid] = [c for c in (r.get("ok") or []) if c in INDIVIDUAL]
            for f in r.get("findings", []) or []:
                findings.append(Finding(
                    criterion=_valid_criterion(f.get("criterion"), "item"), severity=_sev(f.get("severity")),
                    problem=str(f.get("problem", "")).strip(), fix=str(f.get("fix", "")).strip(),
                    quotes=[str(f.get("quote", "")).strip()], rids=[rid], scope="item"))
    return findings, ok


def run_set_checks(llm: LLM, doc: Document, items: list[Item],
                   coverage: list[dict] | None = None) -> list[Finding]:
    coverage = coverage if coverage is not None else []
    reqs = [i for i in items if i.kind == "requirement"]
    idx = "\n".join(f"- {i.rid} = {i.doc_id}" for i in reqs)
    out: list[Finding] = []
    for name, task in SET_TASKS.items():
        print(f"  набор: {name}")
        data = llm.json(SYSTEM, _doc_block(doc) + "\n\n" + task.format(
            items=idx, criteria=_criteria_block(SET)) + SET_SCHEMA
            + (COVERAGE_SCHEMA if name == "completeness" else ""), tag=f"set_{name}")
        if name == "completeness":
            coverage.extend(c for c in (data.get("coverage") or []) if isinstance(c, dict))
        valid = {i.rid for i in items}
        for f in data.get("findings", []) or []:
            quotes = f.get("quotes") or ([f["quote"]] if f.get("quote") else [])
            out.append(Finding(
                criterion=_valid_criterion(f.get("criterion"), "set"), severity=_sev(f.get("severity")),
                problem=str(f.get("problem", "")).strip(), fix=str(f.get("fix", "")).strip(),
                quotes=[str(q).strip() for q in quotes if str(q).strip()],
                rids=[r for r in (f.get("rids") or []) if r in valid], scope="set"))
    return out


def verify(doc: Document, items: list[Item], findings: list[Finding]) -> tuple[list[Finding], list[Finding]]:
    """Keep findings whose quotes exist in the document; attach line numbers and missing rids."""
    from .guard import Located, norm
    guard = Guard(doc)
    kept, dropped = [], []
    by_line = sorted(items, key=lambda i: i.line)
    # table rows are shown to the model as "Header: value; ..." — a quote of that rendering is
    # still the document's text, so it is accepted and pinned to the row's line
    rendered = [(norm(i.full_text), i.line) for i in items]

    def locate(q: str) -> Located:
        hit = guard.locate(q)
        if hit.ok:
            return hit
        nq = norm(q)
        if len(nq) >= 4:
            for text, line in rendered:
                if nq in text:
                    return Located(q, line, True)
        return hit

    for f in findings:
        located = [locate(q) for q in f.quotes]
        good = [l for l in located if l.ok]
        if not good or not f.problem:
            dropped.append(f)
            continue
        f.quotes = [l.quote for l in good]
        f.lines = [l.line for l in good]
        if not f.rids:   # map a quote to the item that contains its line
            for ln in f.lines:
                owner = [i for i in by_line if i.line <= ln]
                if owner:
                    f.rids.append(owner[-1].rid)
        kept.append(f)
    return _dedupe(kept), dropped


GROUPS = {"correct": "consistency", "set_consistent": "consistency",
          "complete": "completeness", "set_complete": "completeness"}


def _stems(text: str) -> set[str]:
    import re
    return {w[:5] for w in re.findall(r"[a-zа-яё0-9]{4,}", text.lower())}


def _same_defect(a: Finding, b: Finding) -> bool:
    """Same lines of the document, same family of criteria, and the explanations overlap."""
    if not set(a.lines) & set(b.lines):
        return False
    if GROUPS.get(a.criterion, a.criterion) != GROUPS.get(b.criterion, b.criterion):
        return False
    if "rule" in (a.source, b.source):     # a rule's wording is generic: same line + family is enough
        return True
    sa, sb = _stems(a.problem + " " + a.fix + " " + " ".join(a.quotes)), \
        _stems(b.problem + " " + b.fix + " " + " ".join(b.quotes))
    return len(sa & sb) / max(1, len(sa | sb)) >= 0.10


def _dedupe(findings: list[Finding]) -> list[Finding]:
    """One defect = one entry. The kept entry is the most severe; set-level wins (it quotes both
    sides); rids and quotes of the merged duplicates are added to it."""
    order = sorted(findings, key=lambda f: (SEVERITY_ORDER[f.severity], f.scope != "set", f.source != "llm",
                                            -len(f.quotes)))
    kept: list[Finding] = []
    for f in order:
        twin = next((k for k in kept if _same_defect(k, f)), None)
        if twin is None:
            kept.append(f)
            continue
        for r in f.rids:
            if r not in twin.rids:
                twin.rids.append(r)
        for q, ln in zip(f.quotes, f.lines):
            if ln not in twin.lines:
                twin.quotes.append(q)
                twin.lines.append(ln)
    return kept


def coverage_findings(doc: Document, items: list[Item], coverage: list[dict]) -> list[Finding]:
    """Functional requirements that no acceptance criterion checks become a traceability finding."""
    by_rid = {i.rid: i for i in items}
    out = []
    for c in coverage:
        rid = str(c.get("rid", ""))
        it = by_rid.get(rid)
        if not it or it.kind != "requirement":
            continue
        covered = [r for r in (c.get("covered_by") or []) if r in by_rid]
        missing = str(c.get("missing") or "").strip()
        if covered and not missing:
            continue
        what = "ни один критерий приёмки не проверяет это требование" if not covered else \
            f"критерии приёмки ({', '.join(covered)}) не проверяют: {missing}"
        out.append(Finding(
            "traceable", "major" if not covered else "minor",
            f"{it.doc_id}: {what}." + (f" Не покрыто: {missing}" if not covered and missing else ""),
            "Добавить критерии приёмки «исходные условия — действие — ожидаемый результат» на эти сценарии.",
            [it.text[:80]], [rid], scope="set", source="llm"))
    return out


def to_json(res: CheckResult) -> str:
    return json.dumps({
        "items": [i.__dict__ for i in res.items],
        "findings": [f.__dict__ for f in res.findings],
        "dropped": [f.__dict__ for f in res.dropped],
        "ok": res.ok,
        "coverage": res.coverage,
    }, ensure_ascii=False, indent=2)
