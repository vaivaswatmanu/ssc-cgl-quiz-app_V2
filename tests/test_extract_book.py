"""Generated book pages and a temporary bank, with no personal or external PDFs."""
from contextlib import closing
import hashlib
import json
import shutil

import pymupdf as pdf
import pytest

from database.init_db import connect, initialize
from extraction.classification.chapters import inherit
from extraction.extract_book import run
from extraction.import_shift import run as import_shift
from extraction.parsers.book_labels import exam_label
from extraction.validate_book import recheck, validate

TAG = "SSC CGL Tier-I 03/04/2024 (2nd Shift)"
CHOICES = "(a) Choice 4  (b) Choice 1  (c) Choice 3  (d) Choice 2"


def put(page, x, y, text):
    page.insert_text((x, y), text, fontsize=9)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(root, name):
    return json.loads((root / (name + ".json")).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def bank(bundle, tmp_path_factory):
    source, _, export, _ = bundle
    tmp = tmp_path_factory.mktemp("chapter")
    db = tmp / "bank.db"
    initialize(db)
    _, result = import_shift(export, database=db, assets=tmp / "assets",
                             sources=source.parent, reports=tmp / "reports")
    assert result["status"] == "imported"
    with closing(connect(db)) as conn, conn:
        conn.execute("UPDATE papers SET usage_type='practice'")
        conn.execute("UPDATE questions SET answer_key_status='official_key' WHERE question_number=1")
        conn.execute("""
            INSERT INTO papers(id, exam, tier, exam_date, shift, usage_type) VALUES
            ('r','CGL',1,'2024-04-03',3,'reserved'), ('u','CHSL',2,'2024-04-04',1,'unassigned')
        """)
    return db


def extract(path, db, pages=(1,), keys=(), **kwargs):
    before = digest(db)
    out, summary = run(path, digest(path), pages, keys, runs=path.parent / "runs", database=db, **kwargs)
    assert digest(db) == before
    assert load(out, "summary") == summary
    assert load(out, "import_report")["status"] == "not_attempted"
    result = load(out, "validated")
    assert validate(load(out, "raw"), out) == (result, load(out, "issues"), summary)
    assert recheck(out, db) == summary
    return out, result["questions"], summary


def make_sample(path, *, prompt="Prompt 1", tag=TAG, answer="1. (d)", choices=CHOICES, heading=True):
    with pdf.open() as doc:
        page = doc.new_page()
        if heading:
            put(page, 35, 55, "Chapter 2: Examples")
        put(page, 35, 80, f"1. {prompt}")
        put(page, 35, 100, tag)
        put(page, 35, 120, choices)
        put(page, 35, 160, "Answers and Solutions")
        put(page, 35, 180, answer)
        doc.save(path)


def test_across_columns_pages_and_images(bank, tmp_path):
    path = tmp_path / "wrong-2026-shift-9.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        put(page, 34, 17, "Header")
        put(page, 34, 837, "Footer")
        page.draw_line((297, 30), (297, 810))
        # Intentional drawing order. Finish the first question in the next column.
        put(page, 315, 65, CHOICES)
        put(page, 315, 95, "11. Prompt 4")
        put(page, 315, 115, "SSC CGL Tier I 3rd April 2024 Shift 2")
        put(page, 315, 135, "(1) Choice 1   (2) Choice 2")
        put(page, 35, 60, "Chapter 3: Practice")
        put(page, 35, 100, "Q10. Prompt 1")
        put(page, 35, 120, TAG)
        page = doc.new_page()
        put(page, 35, 65, "(3) Choice 3   (4) Choice 4")
        put(page, 35, 100, "12.")
        page.draw_circle((65, 122), 10, fill=(0, 0, 0))
        put(page, 35, 160, TAG)
        put(page, 35, 196, "(a)")
        put(page, 95, 196, "(b)")
        put(page, 155, 196, "(c)")
        put(page, 215, 196, "(d)")
        for i in range(4):
            x = 53 + i*60
            page.draw_rect((x, 188, x+10+i, 196), fill=(0, 0, 0))
        put(page, 315, 60, "13. Raster illustration")
        put(page, 315, 82, TAG)
        pix = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 18, 18), False)
        pix.clear_with(255)
        pix.set_rect(pdf.IRect(3, 3, 15, 15), (50, 100, 160))
        page.insert_image((318, 95, 360, 137), pixmap=pix)
        put(page, 315, 165, "(a) One  (b) Two  (c) Three  (d) Four")
        page = doc.new_page()
        put(page, 35, 50, "Answer Key")
        put(page, 35, 80, "10.(d)   11. (1)  12. (b)")
        put(page, 315, 80, "13. (c) Explanation with 10. (a) inside.")
        doc.save(path)
    before = digest(path)
    out, questions, summary = extract(path, bank, (1, 2), (3,))
    assert before == digest(path)
    assert summary["withheld"] == 0
    assert summary["issues"] == {"paper_only": 2}
    assert summary["matched_originals"] == 2 and summary["assets"] == 6
    a, b, c, d = questions
    assert [q["source_question_number"] for q in questions] == [10, 11, 12, 13]
    assert [q["question_number"] for q in questions] == [1, 4, None, None]
    assert [q["correct_option"] for q in questions] == [4, 1, 2, 3]
    assert a["original_answer"] == {"answer_key_status": "official_key", "original_option": 2, "book_option": 4}
    assert a["answer_key_status"] == "publisher_key" and a["answer_key_page"] == 3
    assert a["validation_status"] == b["validation_status"] == "auto_validated"
    assert a["exam_metadata"]["exam_year"] is None and a["chapter"] == "Practice"
    assert [r["column"] for r in a["regions"]] == [1, 2]
    assert (b["source_page"], b["source_page_end"]) == (1, 2)
    assert c["question"] is None and c["images"] and c["options"] == [None]*4 and all(c["option_images"])
    assert c["validation_status"] == d["validation_status"] == "needs_review"
    assert "Explanation" not in (out / "raw.json").read_text()
    assert len(list(out.rglob("*.png"))) == 6
    (out / d["images"][0]).write_bytes(b"changed")
    assert validate(load(out, "raw"), out)[2]["issues"]["invalid_image"] == 1
    with pytest.raises(ValueError, match="Chapter files"):
        recheck(out, bank)


def test_inherit_matched_chapter_topic_without_changing_key_or_difficulty(bank, tmp_path):
    path = tmp_path / "chapter.pdf"
    db = tmp_path / "copy.db"
    shutil.copyfile(bank, db)
    make_sample(path, heading=False)
    out, _, _ = extract(path, db, chapter="SPOT THE ERROR")
    settings = dict(database=db, exports=tmp_path / "labels")
    assert inherit(out, **settings)[1] == {"mode": "dry_run", "matches": 1, "changes": 1}
    assert inherit(out, apply=True, **settings)[1]["changes"] == 1
    assert inherit(out, apply=True, **settings)[1]["changes"] == 0
    with closing(connect(db)) as conn, conn:
        assert conn.execute("""
            SELECT q.question_number, parent.name, t.name, q.correct_option, q.difficulty
            FROM questions q JOIN topics t ON q.topic_id=t.id JOIN topics parent ON parent.id=t.parent_id
        """).fetchall() == [(1, "Grammar", "Error Spotting", 2, None)]
        conn.execute("UPDATE papers SET usage_type='reserved' WHERE usage_type='practice'")
    with pytest.raises(ValueError):
        inherit(out, apply=True, **settings)


def test_recheck_refuses_stale_practice_allocation(bank, tmp_path):
    path = tmp_path / "change.pdf"
    db = tmp_path / "copy.db"
    shutil.copyfile(bank, db)
    make_sample(path)
    out, _, _ = extract(path, db)
    with closing(connect(db)) as conn, conn:
        conn.execute("UPDATE papers SET usage_type='reserved' WHERE usage_type='practice'")
    with pytest.raises(ValueError, match="changed"):
        recheck(out, db)


@pytest.mark.parametrize("answer,issue,status", [
    ("1. (b)", "answer_conflict", "disputed"),
    ("1. (e)", "invalid_key", "unverified"),
    ("1. (d) 1. (a)", "ambiguous_key", "disputed"),
    ("1. (d) or (b)", "ambiguous_key", "disputed"),
    ("2. (d)", "missing_key", "unverified"),
])
def test_key_evidence(bank, tmp_path, answer, issue, status):
    path = tmp_path / "keys.pdf"
    make_sample(path, answer=answer)
    out, (q,), summary = extract(path, bank)
    assert summary["issues"] == {issue: 1}
    assert q["answer_key_status"] == status and q["correct_option"] is None
    assert q["original_answer"]["book_option"] == 4 and q["validation_status"] == "needs_review"
    if issue == "missing_key":
        assert load(out, "raw")["evidence"] == []
    else:
        assert q["answer_key_evidence"]


@pytest.mark.parametrize("tag,reason", [
    ("SSC CGL Tier-I 03-04-2024 Shift 3", "protected_paper"),
    ("SSC CHSL Tier-II 04.04.2024 Shift 1", "protected_paper"),
    ("SSC CGL Tier-I 31/04/2024 Shift 2", "unknown_paper"),
    ("SSC CGL Tier-I 03/04/2024 Evening", "unknown_paper"),
    ("SSC CGL Tier-I 03/04/2024 Shift 2 Shift 3", "ambiguous_exam"),
    ("", "missing_exam"),
])
def test_hidden_occurrences_leave_no_content(bank, tmp_path, tag, reason):
    path = tmp_path / "protected.pdf"
    make_sample(path, tag=tag, prompt="PRIVATE_PROMPT", choices="(a) AA (b) BB (c) CC (d) DD")
    out, qs, summary = extract(path, bank)
    assert not qs and summary["issues"] == {reason: 1}
    assert load(out, "raw")["evidence"] == []
    assert all("PRIVATE_PROMPT" not in file.read_text() for file in out.glob("*.json"))
    assert not list(out.rglob("*.png"))


@pytest.mark.parametrize("link", ["hash", "transitive", "unknown", "review", "registered"])
def test_block_connected_questions_including_reordered_choices(bank, tmp_path, link):
    path = tmp_path / "duplicate.pdf"
    make_sample(path)
    db = tmp_path / "copy.db"
    shutil.copyfile(bank, db)
    with closing(connect(db)) as conn, conn:
        qid, key = conn.execute("SELECT id,content_hash FROM questions WHERE question_number=1").fetchone()
        if link == "registered":
            conn.execute("INSERT INTO source_files(id, filename, file_path, file_hash) VALUES ('book','a','a',?)",
                         (digest(path),))
        elif link == "review":
            conn.execute("UPDATE questions SET validation_status='needs_review' WHERE id=?", (qid,))
        elif link == "transitive":
            conn.execute("INSERT INTO questions(id,paper_id,duplicate_of) VALUES ('middle',NULL,?)", (qid,))
            conn.execute("INSERT INTO questions(id,paper_id,duplicate_of) VALUES ('other','r','middle')")
        else:
            conn.execute("INSERT INTO questions(id,paper_id,content_hash) VALUES ('other',?,?)",
                         (None if link == "unknown" else "r", key))
    if link == "registered":
        with pytest.raises(PermissionError):
            extract(path, db)
    else:
        out, qs, summary = extract(path, db)
        assert not qs and summary["issues"] == {"protected_duplicate": 1}
        assert "Prompt 1" not in (out / "raw.json").read_text()


def test_approval_geometry_and_metadata(bank, tmp_path):
    path = tmp_path / "test.pdf"
    make_sample(path, heading=False)
    with pytest.raises(PermissionError):
        run(path, "a"*64, [1], runs=tmp_path / "nothing", database=bank)
    for pages, keys in [([], []), ([0], []), ([1], [1]), ([1, 3], []), ([1], [2])]:
        with pytest.raises(ValueError):
            extract(path, bank, pages, keys)
    with pytest.raises(ValueError, match="chapter"):
        extract(path, bank)
    out, (q,), summary = extract(path, bank, chapter="Reviewed title", columns=1)
    assert q["chapter"] == "Reviewed title" and not summary["issues"]
    assert extract(path, bank, chapter="Reviewed title")[0] != out
    assert exam_label("SSC CGL 09-09-2024 Morning")["shift_label"] == "Morning"
    assert exam_label("SSC CGL 09-09-2024 Morning")["shift"] is None


def test_same_book_duplicate_with_later_unassigned_tag(bank, tmp_path):
    path = tmp_path / "mixed.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        put(page, 35, 55, "Chapter 2: Examples")
        for x, n, tag in [(35, 1, TAG), (312, 2, "SSC CHSL Tier-II 04/04/2024 Shift 1")]:
            put(page, x, 80, f"{n}. Prompt 1")
            put(page, x, 100, tag)
            put(page, x, 120, CHOICES if n == 1 else "(a) Choice 1 (b) Choice 2 (c) Choice 3 (d) Choice 4")
        put(page, 312, 180, "Answer Key")
        put(page, 312, 200, "1. (d) 2. (b)")
        doc.save(path)
    out, qs, summary = extract(path, bank)
    assert not qs and summary["issues"] == {"protected_paper": 1, "protected_duplicate": 1}
    assert "Prompt 1" not in (out / "raw.json").read_text()
    assert load(out, "raw")["evidence"] == []


def test_protected_images_and_key_leave_no_files(bank, tmp_path):
    path = tmp_path / "blocked.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        put(page, 35, 55, "Chapter 2: Examples")
        put(page, 35, 80, "1. PRIVATE")
        page.draw_circle((77, 100), 10, fill=(0, 0, 0))
        put(page, 35, 135, "SSC CGL Tier I 03-04-2024 Shift 3")
        put(page, 35, 160, CHOICES)
        put(page, 35, 200, "Answer Key")
        put(page, 35, 220, "1. (b)")
        doc.save(path)
    out, qs, summary = extract(path, bank)
    assert summary["issues"] == {"protected_paper": 1}
    assert not qs and not list(out.rglob("*.png"))
    assert "PRIVATE" not in (out / "raw.json").read_text()
    assert not load(out, "raw")["evidence"]


@pytest.mark.parametrize("choices,problem", [
    ("(a) a (c) c (b) b (d) d", "option_order"),
    ("(a) a (b) b (c) c", "option_order"),
    ("(a) a (b) (c) c (d) d", "empty_field"),
])
def test_invalid_options_withheld(bank, tmp_path, choices, problem):
    path = tmp_path / "options.pdf"
    make_sample(path, choices=choices)
    _, qs, summary = extract(path, bank)
    assert not qs and summary["issues"] == {problem: 1}


def test_unknown_tier_needs_an_exact_match(bank, tmp_path):
    path = tmp_path / "tier.pdf"
    make_sample(path, tag="SSC CGL 03/04/2024 Shift-2")
    _, (q,), _ = extract(path, bank)
    assert q["question_number"] == 1 and q["exam_metadata"]["tier"] is None
    path = tmp_path / "tier-other.pdf"
    make_sample(path, prompt="Unknown", tag="SSC CGL 03/04/2024 Shift-2")
    _, qs, summary = extract(path, bank)
    assert not qs and summary["issues"] == {"incomplete_metadata": 1}


def test_chapter_boundary_and_duplicate_numbers(bank, tmp_path):
    path = tmp_path / "chapters.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        for x in (35, 315):
            put(page, x, 50, "Chapter 1: Practice")
            put(page, x, 80, "1. Prompt 1")
            put(page, x, 100, TAG)
            put(page, x, 120, CHOICES)
        doc.save(path)
        put(page, 315, 200, "Chapter 2: Examples")
        doc.save(tmp_path / "multiple.pdf")
    _, qs, summary = extract(path, bank)
    assert not qs and summary["issues"] == {"ambiguous_number": 2}
    with pytest.raises(ValueError, match="one chapter"):
        extract(tmp_path / "multiple.pdf", bank)


def ruled_page(doc, cols):
    page = doc.new_page()
    page.draw_rect(page.rect, width=0, color=None, fill=(1, 1, 1))
    for y in (23, 817):
        page.draw_line((32, y), (562, y), width=.75)
    for x in ([297] if cols == 2 else [204, 391]):
        page.draw_line((x, 25), (x, 815), width=.75)
    return page


@pytest.mark.parametrize("reference,problem", [("(1)", None), ("(4)", "reference_conflict")])
def test_pinnacle_separate_key_and_numeric_choices(bank, tmp_path, reference, problem):
    path = tmp_path / "two.pdf"
    with pdf.open() as doc:
        page = ruled_page(doc, 2)
        page.insert_text((40, 50), "SPOT THE ERROR", fontsize=16)
        page.insert_text((40, 85), "SSC CGL 2023 Tier - I", fontsize=12)
        put(page, 32, 100, "Q.7. Select (1) (2) (3) (4) in this order.")
        put(page, 32, 120, "SSC CGL 03/04/2024 (Shift 2)")
        put(page, 32, 140, "(a) (2)  (b) (3)  (c) (1)  (d) (4)")
        put(page, 310, 60, "Solutions :-")
        page = ruled_page(doc, 2)
        put(page, 32, 60, f"Sol.7.(c) {reference} PRIVATE_EXPLANATION")
        page.insert_text((310, 60), "Next examination", fontsize=12)
        put(page, 310, 88, "Sol.7.(b)")
        doc.save(path)
    out, (q,), summary = extract(path, bank, keys=(2,), layout="pinnacle")
    assert q["options"] == ["(2)", "(3)", "(1)", "(4)"]
    assert q["exam_metadata"]["tier"] == 1 and q["exam_metadata"]["exam_year"] == 2023
    assert q["exam_metadata"]["exam_date"] == "2024-04-03"
    assert q["source_question_number"] == 7 and q["question_number"] is None
    assert q["answer_key_page"] == 2 and q["chapter"] == "SPOT THE ERROR"
    assert q["correct_option"] == (None if problem else 3)
    assert summary["issues"].get("reference_conflict", 0) == int(bool(problem))
    assert "PRIVATE_EXPLANATION" not in (out / "raw.json").read_text()
    with pytest.raises(ValueError, match="column rules"):
        extract(path, bank, keys=(2,), layout="pinnacle", columns=3)


def test_pinnacle_interleaved_solutions_and_private_audit(bank, tmp_path):
    path = tmp_path / "three.pdf"
    with pdf.open() as doc:
        page = ruled_page(doc, 3)
        page.insert_text((32, 48), "Examples", fontsize=16)
        for i, x in enumerate([32, 215, 402], 1):
            put(page, x, 80, f"Q.{i}. Prompt 1")
            if i == 2:
                page.draw_rect((x, 86, x+12, 96), fill=(0, 0, 0))
            put(page, x, 115, TAG if i != 3 else "SSC CGL Tier-I 03/04/2024 Shift 3")
            put(page, x, 139, "(a) Choice 4  (b) Choice 1")
            put(page, x, 152, "(c) Choice 3  (d) Choice 2")
            put(page, x, 180, f"Sol.{i}.(d)Explanation")
            put(page, x, 200, "PRIVATE_SOLUTION")
        doc.save(path)
    out, audit = run(path, None, [1], audit=True, layout="pinnacle", columns=3,
                     database=bank, runs=tmp_path / "audit")
    assert audit["content_exported"] is False and not audit["issues"]
    assert audit["questions"] == audit["four_choices"] == audit["publisher_keys"] == 3
    assert audit["paper_lookup"] == {"practice_paper": 2, "protected_paper": 1}
    assert {f.name for f in out.iterdir()} == {"summary.json", "layout.json"}
    assert all("Prompt" not in f.read_text() for f in out.iterdir())
    out, (q,), summary = extract(path, bank, layout="pinnacle", columns=3)
    assert summary["issues"] == {"protected_duplicate": 1, "protected_paper": 1, "paper_only": 1}
    assert q["source_question_number"] == 2 and q["correct_option"] == 4
    assert q["images"] and q["assets"][0]["asset_type"] == "diagram"
    assert "PRIVATE_SOLUTION" not in (out / "raw.json").read_text()
