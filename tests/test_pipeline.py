"""Offline tests: no model, no network (LLM_PROVIDER=mock and a scripted fake)."""
from pathlib import Path

import pytest

from reqcheck.checks import verify
from reqcheck.cli import main
from reqcheck.criteria import Finding
from reqcheck.guard import Guard
from reqcheck.llm import parse_json
from reqcheck.reader import read_document
from reqcheck.rules import run as run_rules
from reqcheck.segmenter import segment

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "requirements.md"


@pytest.fixture(scope="module")
def doc():
    return read_document(DOC)


@pytest.fixture(scope="module")
def items(doc):
    return segment(doc)


def test_segmentation_keeps_document_ids(items):
    by_doc = {i.doc_id: i for i in items}
    for fid in ("Ф-1", "Ф-2", "Ф-3", "Ф-4"):
        assert fid in by_doc and by_doc[fid].kind == "requirement"
    assert by_doc["Ф-2"].text.startswith("Месяц определяется по дате совершения покупки")
    reqs = [i for i in items if i.kind == "requirement"]
    assert [i.rid for i in reqs] == [f"R-{n:02d}" for n in range(1, len(reqs) + 1)]


def test_tables_lists_and_meta(items):
    texts = {i.doc_id: i for i in items}
    assert any(i.doc_id.startswith("Критерии приемки") for i in items)
    assert texts["Логика работы метода, п. 5"].text.startswith("При отклонении суммы")
    # review checklist and sign-off are not requirements
    assert all(i.kind == "meta" for i in items if "Ревью требований" in i.section)
    # a code example belongs to the statement before it
    assert any("Карта не найдена" in " ".join(i.extra) for i in items)


def test_guard_accepts_verbatim_and_rejects_invented(doc):
    g = Guard(doc)
    hit = g.locate("Месяц определяется по дате совершения покупки в Алматы")
    assert hit.ok and doc.lines[hit.line - 1].lstrip().startswith("* **Ф-2.**")
    assert g.locate("«Порог, ₸»").ok                    # quotes and markdown are normalised
    assert not g.locate("Порог задаётся в долларах США").ok
    assert not g.locate("").ok


def test_verify_drops_findings_without_real_quote(doc, items):
    good = Finding("correct", "critical", "противоречие", "исправить",
                   ["Февральский счётчик вырос на 4 000 ₸"], ["R-15"])
    fake = Finding("complete", "major", "выдумка", "x", ["Система шифрует данные ГОСТ 34.12"], ["R-05"])
    kept, dropped = verify(doc, items, [good, fake])
    assert kept == [good] and dropped == [fake]
    assert good.lines and good.lines[0] > 0


def test_rules_find_placeholders(items):
    found = run_rules(items)
    assert any("заполняются тестировщиками" in f.quotes[0] for f in found)
    assert any("Prod" in f.problem for f in found)
    checklist = [f for f in found if f.criterion == "modifiable"]
    assert len(checklist) == 1 and len(checklist[0].rids) == 14


def test_parse_json_variants():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('ответ: {"findings": []} конец') == {"findings": []}
    assert parse_json('[{"x": 1}]') == {"findings": [{"x": 1}]}
    with pytest.raises(ValueError):
        parse_json("нет json")


def test_end_to_end_report_sections(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "report.md"
    assert main([str(DOC), str(out), "--provider", "mock", "--env", "nonexistent"]) == 0
    md = out.read_text(encoding="utf-8")
    for h in ("## 1. Паспорт прогона", "## 2. Как агент нарезал требования", "## 3. Проверка каждого требования",
              "## 4. Проверка всего набора требований", "## 5. Сводка", "## 6. Итог"):
        assert h in md
    assert "| R-05 | Ф-1 |" in md
    assert (tmp_path / "report.json").exists()


def test_pdf_input(tmp_path):
    pdf = ROOT / "tests" / "fixtures_requirements.pdf"
    items = segment(read_document(pdf))
    ids = {i.doc_id for i in items}
    assert {"Ф-1", "Ф-2", "Ф-3", "Ф-4"} <= ids


def test_missing_model_config_is_a_clear_error(tmp_path, monkeypatch, capsys):
    for k in ("LLM_PROVIDER", "GEMINI_API_KEY", "OPENAI_API_KEY", "OLLAMA_BASE_URL", "OLLAMA_MODEL"):
        monkeypatch.delenv(k, raising=False)
    assert main([str(DOC), str(tmp_path / "r.md"), "--env", "nonexistent"]) == 2
    assert "GEMINI_API_KEY" in capsys.readouterr().err


def test_guard_accepts_quote_spanning_list_items(doc):
    g = Guard(doc)
    q = "1. Проверить пользовательскую сессию.\n\n\n2. Проверить принадлежность карты клиенту."
    assert g.locate(q).ok


def test_duplicates_merge_and_distinct_defects_stay():
    from reqcheck.checks import _dedupe
    a = Finding("correct", "critical", "Метод сохранения порога вызывается через GET, это меняет данные",
                "Указать POST", ["REST type GET"], ["R-19"], scope="item", lines=[190])
    b = Finding("set_consistent", "critical", "Для метода сохранения указан тип GET, данные меняются методом чтения",
                "Заменить GET на POST", ["Сохранение порога", "REST type GET"], ["R-18", "R-19"],
                scope="set", lines=[189, 190])
    c = Finding("singular", "minor", "Два требования в одном", "Разделить", ["REST type GET"], ["R-19"],
                lines=[190])
    kept = _dedupe([a, b, c])
    assert len(kept) == 2 and b in kept and c in kept
    assert set(b.rids) == {"R-18", "R-19"}


def test_uncovered_requirement_becomes_traceability_finding(doc, items):
    from reqcheck.checks import coverage_findings
    fr = next(i for i in items if i.doc_id == "Ф-4")
    ac = next(i for i in items if i.doc_id.startswith("Критерии приемки"))
    out = coverage_findings(doc, items, [{"rid": fr.rid, "covered_by": [], "missing": "смена порога"},
                                         {"rid": ac.rid, "covered_by": [ac.rid], "missing": ""}])
    assert len(out) == 1 and out[0].criterion == "traceable" and out[0].rids == [fr.rid]
    kept, dropped = verify(doc, items, out)
    assert kept and not dropped
