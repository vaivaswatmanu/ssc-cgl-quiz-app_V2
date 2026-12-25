"""Isolated batch imports and answer-free classification on synthetic PDFs."""
from contextlib import closing
from copy import deepcopy
import json
import shutil

import pymupdf as pdf
import pytest

from database.init_db import connect, initialize
from extraction.batch import extract, import_batch, review_code
from extraction.classification.chapters import canonical
from extraction.classification.exchange import CATALOG, export_batches, import_labels
from extraction.parsers.shift_parser import continuation, SUBJECTS
from extraction.quality import run as quality
from extraction.validate_shift import check_passages


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_review_codes_withhold_untrusted_details():
    assert review_code(ValueError("Unsupported continuation or layout on page 2")) == "unsupported_continuation"
    assert review_code(ValueError("Private prompt")) == "ValueError"


@pytest.fixture
def staged(bundle, tmp_path):
    source, _, _, _ = bundle
    folder = tmp_path/"sources"/"2024"
    folder.mkdir(parents=True)
    shutil.copyfile(source, folder/"a.pdf")
    shutil.copyfile(source, folder/"copy.pdf")
    (folder/"bad.pdf").write_bytes(b"not a PDF")
    db = tmp_path/"test.db"
    initialize(db)
    opts = dict(database=db, batches=tmp_path/"runs", sources=folder.parent)
    out, result = extract([folder], **opts)
    assert result["statuses"] == {"ready": 1, "duplicate": 1, "review": 1}
    assert "Prompt" not in (out/"manifest.json").read_text()
    return out, dict(**opts, assets=tmp_path/"assets")


def test_mixed_batch_idempotence_and_privacy(staged):
    out, opts = staged
    folder, report = import_batch(out, **opts)
    assert report["inserted_questions"] == 100 and report["skipped"] == 2
    assert "Prompt" not in (folder/"import_report.json").read_text()
    assert import_batch(out, **opts)[1]["statuses"] == {"already_imported": 1}
    with closing(connect(opts["database"])) as db:
        assert db.execute("SELECT usage_type FROM papers").fetchall() == [("unassigned",)]
        assert not db.execute("SELECT id FROM practice_questions").fetchall()
    assert len(list((out.parent.parent/"backups").glob("*.db"))) == 1
    audit, stats = quality([out, out], database=opts["database"], assets=opts["assets"], reports=opts["batches"])
    assert stats["practice"]["available"] == stats["protected_visible"] == 0
    assert stats["batch_statuses"] == {"ready": 1, "duplicate": 1, "review": 1}
    assert stats["integrity"] == "ok" and stats["missing_images"] == 0
    assert len(read(audit/"review.json")) == 1
    assert all("Prompt" not in f.read_text(encoding="utf-8") for f in audit.glob("*.json"))
    with pytest.raises(ValueError):
        extract([opts["sources"]/"Books"], database=opts["database"], sources=opts["sources"])


def test_changed_batch_rejected(staged):
    out, opts = staged
    path = out/"staging/0001/raw.json"
    path.write_text(path.read_text(encoding="utf-8")+" ", encoding="utf-8")
    assert import_batch(out, **opts)[1]["statuses"] == {"failed": 1}
    assert not opts["assets"].exists()


def test_safe_fourth_image(tmp_path):
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page()
        pix = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 10, 10), False)
        pix.clear_with(255)
        pix.set_rect(pdf.IRect(2, 2, 5, 5), (0, 0, 0))
        page.insert_image((52, 67, 152, 167), pixmap=pix)
        q = {"source_page": 1, "options": [{}, {}, {}], "question_number": 1, "spans": [], "raw_text": "Test"}
        marker = {"text": "(4)", "bbox": [34, 70, 45, 81]}
        with pytest.raises(ValueError):
            continuation(page, [marker], 130, q, tmp_path)
        continuation(page, [marker], 189, q, tmp_path)
        assert q["source_page_end"] == 2 and q["options"][3]["asset"]["source_page"] == 2


def test_passage_variants(bundle):
    raw = deepcopy(bundle[3])
    qs = raw["questions"][4:9]
    raw["passages"][0]["content"] = "In this passage, (1) ___ and (2)\n___"
    for i, q in enumerate(qs[:2], 1):
        q["prompt"]["text"] = f"Choose blank no.{i}"
    assert not check_passages(raw)
    for style in ("___(1) and ___(2)", "1___ and 2___", "[1] ___ and [2] ___"):
        raw["passages"][0]["content"] = style
        qs[0]["prompt"]["text"] = "Choose blank 1."
        assert not check_passages(raw)
    raw["passages"][0]["content"] = "___(2) and ___(1)"
    assert check_passages(raw) == {"P005"}
    raw["passages"][0].update(passage_type="reading_comprehension", content="Read this passage.")
    for i, q in enumerate(qs):
        q.update(passage_id="P005", raw_text="Refer to the passage above." if i else "Read this passage.")
        q["prompt"]["text"] = "Question"
    assert not check_passages(raw)
    qs[2]["raw_text"] = "Unrelated"
    assert check_passages(raw) == {"P005"}


@pytest.fixture
def export(staged, tmp_path):
    out, opts = staged
    import_batch(out, **opts)
    settings = dict(database=opts["database"], assets=opts["assets"], exports=tmp_path/"exports")
    assert export_batches(**settings)[1]["questions"] == 0
    with closing(connect(settings["database"])) as db, db:
        db.execute("UPDATE papers SET usage_type='practice'")
    folder, summary = export_batches(**settings, size=5)
    assert summary["questions"] == 100
    chunks = sorted(p.parent for p in folder.glob("*/questions.json"))
    for chunk in chunks:
        data = read(chunk/"response_template.json")
        for row in data["classifications"]:
            topic = next(iter(CATALOG[row["subject"]]))
            row.update(topic=topic, subtopic=CATALOG[row["subject"]][topic][0], confidence=0.91,
                       estimated_time_seconds=45, difficulty="moderate", tags=["example"])
        (chunk/"classifications.json").write_text(json.dumps(data), encoding="utf-8")
    return chunks, settings


def test_classification_roundtrip_and_groups(export):
    chunks, opts = export
    assert len(read(chunks[0]/"questions.json")["questions"]) == 4
    assert read(chunks[1]/"questions.json")["questions"][0]["passage"]
    assert len(list(opts["exports"].rglob("*.png"))) >= 2
    for chunk in chunks:
        body = (chunk/"questions.json").read_text(encoding="utf-8")
        assert "correct_option" not in body and "solution" not in body
    assert import_labels(chunks, **opts)[1]["changes"] == 100
    with closing(connect(opts["database"])) as db:
        assert db.execute("SELECT count(*) FROM topics").fetchone()[0] == 0
    assert import_labels(chunks, apply=True, **opts)[1]["changes"] == 100
    assert import_labels(chunks, apply=True, **opts)[1]["unchanged"] == 100
    with closing(connect(opts["database"])) as db:
        assert db.execute("SELECT count(*) FROM question_tags").fetchone()[0] == 100
        assert db.execute("SELECT DISTINCT difficulty_source FROM questions").fetchall() == [("ai_estimate",)]
    assert canonical(SUBJECTS[0], "SPOT THE ERROR") == ("Grammar", "Error Spotting")
    assert canonical(SUBJECTS[3], "Percentage") == ("Arithmetic", "Percentage")
    assert canonical(SUBJECTS[3], "Unmapped") is None


def test_rule_estimates_keep_their_source_and_cannot_be_relabelled(export):
    chunks, opts = export
    report = import_labels(chunks[:2], rule_estimates=True, apply=True, **opts)[1]
    assert report["difficulty_source"] == "rule_estimate"
    with closing(connect(opts["database"])) as db:
        assert db.execute("SELECT count(*) FROM questions WHERE difficulty_source='rule_estimate'").fetchone()[0] == report["changes"]
    assert not import_labels(chunks[:2], rule_estimates=True, **opts)[1]["changes"]
    with pytest.raises(ValueError, match="Existing classification"):
        import_labels(chunks[:2], **opts)


@pytest.mark.parametrize("change", ["stale", "protected", "unknown", "injection", "duplicate", "existing"])
def test_bad_responses_are_atomic(export, change):
    chunks, opts = export
    target = chunks[1]/"classifications.json"
    result = read(target)
    row = result["classifications"][0]
    with closing(connect(opts["database"])) as db, db:
        if change == "protected":
            db.execute("UPDATE papers SET usage_type='reserved'")
        elif change == "existing":
            db.execute("UPDATE questions SET difficulty_source='empirical' WHERE id=?", (row["id"],))
        elif change == "stale":
            db.execute("UPDATE questions SET question='changed' WHERE id=?", (row["id"],))
        elif change == "injection":
            row["correct_option"] = 1
        elif change == "duplicate":
            result["classifications"].append(row)
        else:
            row["topic"] = "invented"
    target.write_text(json.dumps(result), encoding="utf-8")
    with pytest.raises(ValueError):
        import_labels(chunks[:2], **opts, apply=True)
    with closing(connect(opts["database"])) as db:
        assert not db.execute("SELECT * FROM topics").fetchall()
        assert not db.execute("SELECT 1 FROM questions WHERE topic_id IS NOT NULL").fetchall()
