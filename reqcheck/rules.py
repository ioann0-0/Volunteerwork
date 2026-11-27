"""Checks that need no model: placeholders, unfilled fields, vague words (ISO 29148 5.2.7).

They are cheap, deterministic and never hallucinate; the model covers meaning, these cover form.
"""
from __future__ import annotations

import re

from .criteria import Finding
from .segmenter import Item

# ISO/IEC/IEEE 29148:2018 5.2.7: vague, subjective, open-ended and loophole terms (Russian + English)
VAGUE = [
    "быстро", "быстрый", "медленно", "удобн", "оперативн", "своевременн", "достаточн", "максимально",
    "минимально", "оптимальн", "эффективн", "надёжн", "надежн", "интуитивн", "простой", "просто ",
    "современн", "гибк", "при необходимости", "по возможности", "по мере необходимости", "как правило",
    "обычно", "в основном", "и т.п.", "и т. п.", "и т.д.", "и т. д.", "и др.", "и/или", "соответствующ",
    "надлежащ", "корректно", "правильно", "некоторые", "несколько", "много", "мало", "user-friendly",
    "as appropriate", "if possible", "etc.", "and/or", "fast", "easy",
]
PLACEHOLDER_RX = re.compile(
    r"(?<![\w-])(tbd|tbc|todo|xxx|\?\?\?)(?![\w-])|заполня(ется|ются)\b|будет (определен|уточнен)|уточнить|"
    r"не заполнен|см\. позже", re.I)
EMPTY_VALUE_RX = re.compile(r"^(.+?): (—|-|–|нет данных)$")


def _quote(item: Item, needle: str) -> str:
    i = item.text.lower().find(needle.lower().strip())
    if i < 0:
        return item.text[:120]
    start = max(0, item.text.rfind(" ", 0, max(0, i - 25)) + 1)
    end = item.text.find(" ", i + len(needle) + 25)
    return item.text[start:end if end > 0 else len(item.text)].strip(" ;,")


def run(items: list[Item]) -> list[Finding]:
    out: list[Finding] = []
    for it in items:
        low = it.text.lower()
        if it.kind == "requirement":
            for w in VAGUE:
                if w in low and not re.search(r"\d", w):
                    out.append(Finding(
                        "unambiguous", "minor",
                        f"Размытое слово «{w.strip()}» допускает разные толкования (ISO 29148, 5.2.7).",
                        "Заменить на измеримое условие или конкретное значение.",
                        [_quote(it, w)], [it.rid], source="rule"))
                    break
        m = PLACEHOLDER_RX.search(it.text)
        if m:
            out.append(Finding(
                "complete", "major" if it.kind == "requirement" else "minor",
                f"Заглушка вместо содержания: «{m.group(0)}».",
                "Заполнить раздел до передачи в разработку или явно указать, что он вне рамок.",
                [_quote(it, m.group(0))], [it.rid], source="rule"))
        # "Field: Value: —" in a table row = unfilled field
        for part in it.text.split("; "):
            em = EMPTY_VALUE_RX.match(part.strip())
            if em and not part.lower().startswith(("db field", "поле бд")):
                field = em.group(1).split(": ")[-1]
                out.append(Finding(
                    "complete", "minor",
                    f"Поле «{field}» не заполнено (стоит «{em.group(2)}»).",
                    "Заполнить значение или указать, почему оно не применяется.",
                    [it.text[:120]], [it.rid], source="rule"))
                break
        for pm in re.finditer(r"(\w[\w .]*?): (Prod|Dev): —", it.text):
            out.append(Finding(
                "complete", "major",
                f"Не указан адрес для среды {pm.group(2)}.",
                f"Указать URL метода для среды {pm.group(2)}.",
                [f"{pm.group(2)}: —"], [it.rid], source="rule"))
        if "да / нет" in low and it.kind == "meta":
            out.append(Finding(
                "modifiable", "minor",
                "Пункт чек-листа ревью не отмечен: оставлен шаблонный вариант «Да / Нет».",
                "Провести ревью и проставить отметки.",
                [it.text[:100]], [it.rid], scope="set", source="rule"))
    return _merge_checklist(out)


def _merge_checklist(found: list[Finding]) -> list[Finding]:
    """All unchecked checklist rows become one set-level finding instead of fourteen."""
    rows = [f for f in found if f.criterion == "modifiable" and f.source == "rule"]
    rest = [f for f in found if f not in rows]
    if rows:
        rest.append(Finding(
            "modifiable", "major",
            f"Чек-лист ревью требований не заполнен: {len(rows)} пунктов из {len(rows)} без отметок "
            "«Да / Нет», то есть ревью не проводилось (в том числе по откату, ИБ и согласованию с архитекторами).",
            "Провести ревью, проставить отметки и зафиксировать согласующих.",
            [rows[0].quotes[0]], [r.rids[0] for r in rows], scope="set", source="rule"))
    return rest
