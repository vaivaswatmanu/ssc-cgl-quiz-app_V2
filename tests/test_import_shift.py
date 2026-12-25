"""Exercise the import boundary with real temporary SQLite databases."""
import json
import shutil
import sqlite3
from contextlib import closing

import pytest

from database.init_db import connect, initialize
from extraction import import_shift
from extraction.extract_shift import run as extract
from extraction.importers.shift_bundle import content_hash
from extraction.validate_shift import SOURCE_NOTES, validate


@pytest.fixture
def target(bundle, tmp_path):
    path, _, _, _ = bundle
    db = tmp_path / "bank.db"
    initialize(db)
    return dict(database=db, assets=tmp_path / "assets",
                sources=path.parent, reports=tmp_path / "imports")


def attempt(root, target, status="failed"):
    path, report = import_shift.run(root, **target)
    assert report == json.loads(path.read_text(encoding="utf-8"))
    assert report["status"] == status, report
    assert "Prompt 1" not in path.read_text(encoding="utf-8")
    if status != "imported":
        assert report["inserted"] == {}
    return report


def assert_empty(target):
    with closing(connect(target["database"])) as db:
        for table in ("source_files", "papers", "paper_sections", "passages", "questions", "options",
                      "question_assets", "question_sources", "answer_key_evidence", "validation_issues"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
    assert not list(target["assets"].glob("*"))


def save_bundle(root, raw):
    records, issues, summary = validate(raw, root)
    for name, data in (("raw", raw), ("validated", records), ("issues", issues), ("summary", summary)):
        (root / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")


def test_round_trip_and_duplicate(bundle, target):
    _, _, root, raw = bundle
    digest = raw["source"]["file_hash"]
    result = attempt(root, target, "imported")
    paper = result["paper_id"]
    assert result["inserted"] == {
        "papers": 1, "paper_sections": 4, "questions": 100, "options": 400,
        "source_files": 1, "question_sources": 100, "question_assets": 6,
        "passages": 1, "answer_key_evidence": 100, "validation_issues": 0,
    }
    backups = target["database"].parent / "backups"
    with closing(connect(backups / result["backup"], existing=True)) as original:
        assert original.execute("SELECT count(*) FROM papers").fetchone() == (0,)
    with closing(connect(target["database"])) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("""
            SELECT id, usage_type, completeness_status, exam_year, exam_date, shift, duration_minutes,
                   positive_marks, negative_marks FROM papers
        """).fetchone() == (paper, "unassigned", "complete", None, "2024-04-03", 2, None, None, None)
        assert db.execute("SELECT count(*) FROM practice_questions").fetchone() == (0,)
        assert db.execute("SELECT file_hash, page_count FROM source_files").fetchone() == (digest, 22)
        assert db.execute("""
            SELECT s.position, q.section_question_number, q.question_number, q.correct_option,
                   q.answer_key_status, e.answer_option, e.source_page, qs.source_question_number,
                   qs.raw_text, qs.source_page, qs.answer_key_page, q.id
            FROM questions q JOIN paper_sections s ON s.id=q.section_id
            JOIN question_sources qs ON qs.question_id=q.id
            JOIN answer_key_evidence e ON e.question_id=q.id AND e.source_file_id=qs.source_file_id
            ORDER BY q.question_number
        """).fetchall() == [
            (1+(n-1)//25, 1+(n-1)%25, n, 1+n%4, "publisher_key", 1+n%4, 22, str(n),
             q["raw_text"], q["source_page"], 22, f"{digest}-Q{n:03d}")
            for n, q in enumerate(raw["questions"], 1)]
        assert db.execute("""
            SELECT q.passage_id, p.content FROM questions q JOIN passages p ON p.id=q.passage_id
        """).fetchall() == [(f"{paper}-P005", raw["passages"][0]["content"])] * 2
        bounds, = db.execute("""
            SELECT bounding_box_json FROM question_sources WHERE source_question_number='6'
        """).fetchone()
        assert json.loads(bounds)["passage"]["page"] == raw["passages"][0]["source_page"]
        assert db.execute("""
            SELECT option_number, option_text FROM options WHERE question_id=? ORDER BY option_number
        """, (f"{digest}-Q001",)).fetchall() == [(i, f"Choice {i}") for i in range(1, 5)]
        assert db.execute("""
            SELECT count(*) FROM options o JOIN question_assets a
            ON a.question_id=o.question_id AND o.image_path=a.file_path WHERE option_text IS NULL
        """).fetchone() == (5,)
        for name, in db.execute("SELECT file_path FROM question_assets"):
            assert name.startswith(f"assets/{digest}/")
            assert (target["assets"].parent / name).read_bytes() == (
                root / name.replace(f"{digest}/", "")).read_bytes()
        # A repeat must not overwrite allocation, edits, or historical evidence.
        with db:
            db.execute("UPDATE papers SET usage_type='reserved'")
            db.execute("UPDATE questions SET solution='Reviewed' WHERE question_number=1")
        before = list(db.iterdump())
        attempt(root, target, "already_imported")
        assert list(db.iterdump()) == before
    assert len(list(backups.glob("*.db"))) == 1
    assert len(list(target["reports"].glob("*/import_report.json"))) == 2
    assert json.loads((root / "import_report.json").read_text())["status"] == "not_attempted"
    existing = next(target["assets"].rglob("*.png"))
    existing.write_bytes(b"damaged")
    attempt(root, target)
    assert existing.read_bytes() == b"damaged"


def test_preserve_review_and_conflict(bundle, target, monkeypatch):
    _, _, root, _ = bundle
    copy = shutil.copytree(root, target["database"].parent / "review")
    raw = json.loads((copy / "raw.json").read_text(encoding="utf-8"))
    monkeypatch.setitem(SOURCE_NOTES, raw["source"]["file_hash"], {99: "Check source"})
    raw["evidence"].append(dict(raw["evidence"][0], raw_answer="1. 4", answer_option=4))
    save_bundle(copy, raw)
    attempt(copy, target, "imported")
    with closing(connect(target["database"])) as db:
        assert db.execute("SELECT completeness_status FROM papers").fetchone() == ("partial",)
        assert db.execute("""
            SELECT q.question_number, q.validation_status, q.answer_key_status, q.correct_option,
                   i.issue_type, i.status FROM questions q JOIN validation_issues i ON q.id=i.question_id
            ORDER BY q.question_number
        """).fetchall() == [
            (1, "needs_review", "disputed", None, "ambiguous_key", "open"),
            (99, "needs_review", "publisher_key", 4, "source_wording", "open")]
        assert db.execute("""
            SELECT e.answer_option FROM answer_key_evidence e JOIN questions q ON e.question_id=q.id
            WHERE q.question_number=1 ORDER BY e.answer_option
        """).fetchall() == [(2,), (4,)]
        db.execute("UPDATE papers SET usage_type='practice'")
        assert db.execute("SELECT count(*) FROM practice_questions").fetchone() == (98,)


def test_reject_sample(bundle, target):
    path, db, _, raw = bundle
    sample, _ = extract(path, raw["source"]["file_hash"], runs=target["reports"], database=db)
    assert "Sample" in attempt(sample, target)["error"]
    assert_empty(target)


@pytest.mark.parametrize("problem", ["pdf", "image", "validated", "issues", "summary", "raw",
                                     "bad_key", "escape", "wrong_asset", "missing_option"])
def test_reject_bad_input(bundle, target, problem):
    path, _, root, _ = bundle
    tmp = target["database"].parent
    copy = shutil.copytree(root, tmp / "copy")
    raw = json.loads((copy / "raw.json").read_text(encoding="utf-8"))
    if problem == "pdf":
        target["sources"] = tmp
        (tmp / path.name).write_bytes(path.read_bytes() + b"changed")
    elif problem == "image":
        next(copy.rglob("*.png")).write_bytes(b"damaged")
    elif problem in ("validated", "issues", "summary", "raw"):
        (copy / f"{problem}.json").write_text("{}")
    else:
        if problem == "escape":
            raw["source"]["file_path"] = f"../{target['sources'].name}/{path.name}"
        elif problem == "wrong_asset":
            raw["questions"][50]["options"][0]["asset"] = raw["questions"][50]["prompt"]["asset"]
        elif problem == "bad_key":
            raw["evidence"][0]["answer_option"] = 5
        else:
            raw["questions"][0]["options"].pop()
        save_bundle(copy, raw)
    attempt(copy, target)
    assert_empty(target)


def test_transaction_rollback(bundle, target):
    with closing(connect(target["database"])) as db, db:
        db.execute("""CREATE TRIGGER interrupt_import BEFORE INSERT ON questions
                      WHEN new.question_number=90 BEGIN SELECT RAISE(ABORT, 'test'); END""")
    attempt(bundle[2], target)
    assert_empty(target)


def test_silently_skipped_row_rolls_back(bundle, target):
    with closing(connect(target["database"])) as db, db:
        db.execute("""CREATE TRIGGER omit_source BEFORE INSERT ON question_sources
                      WHEN new.source_question_number='89' BEGIN SELECT RAISE(IGNORE); END""")
    assert "rows" in attempt(bundle[2], target)["error"]
    assert_empty(target)


def test_require_existing_compatible_database(bundle, target):
    with closing(connect(target["database"])) as db, db:
        db.execute("UPDATE schema_migrations SET checksum='test'")
    assert "schema" in attempt(bundle[2], target)["error"]
    assert_empty(target)
    target["database"] = target["database"].with_name("missing.db")
    attempt(bundle[2], target)
    assert not target["database"].exists()


def test_rollback_if_asset_copy_fails(bundle, target, monkeypatch):
    def fail(*args):
        raise OSError("Simulated storage failure")

    monkeypatch.setattr(import_shift, "verify_assets", fail)
    attempt(bundle[2], target)
    assert_empty(target)


def test_rollback_after_publish(bundle, target, monkeypatch):
    class FailingCommit(sqlite3.Connection):
        def commit(self):
            assert len(list(target["assets"].rglob("*.png"))) == 6
            raise sqlite3.OperationalError("Simulated commit failure")

    def fail_commit(path, existing):
        db = sqlite3.connect(path, factory=FailingCommit)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    monkeypatch.setattr(import_shift, "connect", fail_commit)
    attempt(bundle[2], target)
    assert_empty(target)


def test_preserve_existing_assets(bundle, target):
    target_dir = target["assets"] / bundle[3]["source"]["file_hash"]
    target_dir.mkdir(parents=True)
    sentinel = target_dir / "important.txt"
    sentinel.write_bytes(b"keep")
    attempt(bundle[2], target)
    assert sentinel.read_bytes() == b"keep"
    assert list(target["assets"].iterdir()) == [target_dir]
    with closing(connect(target["database"])) as db:
        assert db.execute("SELECT count(*) FROM source_files").fetchone() == (0,)


def test_same_sitting_other_source(bundle, target):
    with closing(connect(target["database"])) as db, db:
        db.execute("""
            INSERT INTO papers(id, exam, tier, exam_date, shift, usage_type)
            VALUES ('previous', 'CGL', 1, '2024-04-03', 2, 'reserved')
        """)
    assert "Sitting" in attempt(bundle[2], target)["error"]
    with closing(connect(target["database"])) as db:
        assert db.execute("SELECT id, usage_type FROM papers").fetchall() == [("previous", "reserved")]


def test_hash_protection(bundle, target):
    key = content_hash({"question": "  Prompt \n 1 ", "options": ["Choice 4", "Choice 1",
                         "Choice 2", "Choice 3"], "assets": []}, None)
    with closing(connect(target["database"])) as db, db:
        db.execute("INSERT INTO papers(id, usage_type) VALUES ('r','reserved')")
        db.execute("INSERT INTO questions(id, paper_id, content_hash) VALUES ('other','r',?)", (key,))
    assert attempt(bundle[2], target, "imported")["questions_with_exact_matches"] == 1
    with closing(connect(target["database"])) as db:
        db.execute("UPDATE papers SET usage_type='practice' WHERE id<>'r'")
        assert db.execute("SELECT count(*) FROM practice_questions").fetchone() == (99,)
        assert not db.execute("SELECT 1 FROM practice_questions WHERE question_number=1").fetchone()


def test_hash_includes_passage_and_image():
    q = {"question": "Café", "options": [None, "x", "y", "z"],
         "assets": [{"option_number": 1, "sha256": "abc"}]}
    key = content_hash(q, "one")
    assert key == content_hash(dict(q, question="Cafe\u0301"), "one")
    assert key != content_hash(q, "two")
    q["assets"][0]["sha256"] = "def"
    assert key != content_hash(q, "one")
