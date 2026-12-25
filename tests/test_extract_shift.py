"""Synthetic booklets exercise the real layout parser without personal PDFs."""
import json
from contextlib import closing
from copy import deepcopy

import pytest

from database.init_db import connect, initialize
from extraction.extract_shift import SAMPLE, run
from extraction.validate_shift import validate


def test_full_bundle(bundle):
    path, db, out, raw = bundle
    result, issues, stats = validate(raw, out)
    assert not issues
    assert stats["questions"] == 100 and stats["options"] == 400
    assert result["paper"]["exam_year"] is None
    assert result["paper"]["exam_date"] == "2024-04-03" and result["paper"]["shift"] == 2
    qs = result["questions"]
    assert [q["question_number"] for q in qs] == list(range(1, 101))
    assert [q["correct_option"] for q in qs] == [1+n%4 for n in range(1, 101)]
    assert all(q["answer_key_status"] == "publisher_key" and q["answer_key_page"] == 22 for q in qs)
    assert qs[0]["options"] == [f"Choice {n}" for n in range(1, 5)]
    assert qs[0]["question"] == "Prompt 1"
    assert qs[4]["source_page"] != qs[5]["source_page"]
    assert qs[4]["passage_id"] == qs[5]["passage_id"] == result["passages"][0]["id"]
    assert qs[50]["question"] is None and qs[50]["images"]
    assert qs[50]["options"] == [None]*4 and all(qs[50]["option_images"])
    assert qs[75]["options"][2] is None and qs[75]["option_images"][2]
    for name in ("raw", "validated", "issues", "summary", "import_report"):
        assert (out / f"{name}.json").is_file()
    assert result == json.loads((out / "validated.json").read_text(encoding="utf-8"))
    with closing(connect(db)) as conn:
        assert conn.execute("SELECT count(*) FROM source_files").fetchone()[0] == 0
    other, stats = run(path, raw["source"]["file_hash"], runs=out.parent, database=db)
    sample = json.loads((other / "validated.json").read_text(encoding="utf-8"))
    assert other != out and stats["mode"] == "sample"
    assert sample["questions"] == [q for q in qs if q["question_number"] in SAMPLE]


@pytest.mark.parametrize("usage", ["reserved", "unassigned", "unknown"])
def test_protection_before_output(bundle, tmp_path, usage):
    path, _, _, raw = bundle
    digest = raw["source"]["file_hash"]
    db, target = tmp_path / "protected.db", tmp_path / "out"
    initialize(db)
    with closing(connect(db)) as conn, conn:
        conn.execute("INSERT INTO source_files(id,filename,file_path,file_hash) VALUES ('f','x','x',?)",
                     (digest,))
        if usage != "unknown":
            conn.execute("INSERT INTO papers(id,usage_type) VALUES ('p',?)", (usage,))
            conn.execute("INSERT INTO questions(id,paper_id) VALUES ('q','p')")
            conn.execute("INSERT INTO question_sources(id,question_id,source_file_id) VALUES ('s','q','f')")
    for value in (digest, "wrong"):
        with pytest.raises(PermissionError):
            run(path, value, True, target, db)
    assert not target.exists()


def test_key_issues_preserve_evidence(bundle):
    _, _, out, original = bundle
    raw = deepcopy(original)
    rows = raw["evidence"]
    rows.append(dict(rows[0], answer_option=4, raw_answer="1. 4"))
    rows[1]["answer_option"] = 0
    rows[2]["subject"] = "different"
    rows.pop(3)
    result, issues, _ = validate(raw, out)
    assert {i["issue_type"] for i in issues} == {"ambiguous_key", "invalid_key", "missing_key"}
    first = result["questions"][0]
    assert first["answer_key_status"] == "disputed" and len(first["answer_key_evidence"]) == 2
    assert all(q["correct_option"] is None and q["validation_status"] == "needs_review"
               for q in result["questions"][:4])


def test_structural_issues(bundle):
    _, _, out, original = bundle
    raw = deepcopy(original)
    qs = raw["questions"]
    qs[0]["options"].reverse()
    qs[1]["source_page"] = 0
    qs[2]["options"][1]["text"] = " "
    qs[3]["section_question_number"] = 20
    qs[5]["passage_id"] = "broken"
    qs[6]["prompt"]["text"] = None
    qs[7], qs[8] = qs[8], qs[7]
    raw["paper"]["exam_date"] = None
    result, issues, _ = validate(raw, out)
    assert result["questions"][0]["correct_option"] is None
    assert len(result["questions"][0]["answer_key_evidence"]) == 1
    assert {i["issue_type"] for i in issues} >= {
        "question_sequence", "inconsistent_metadata", "invalid_source", "section_position",
        "option_order", "empty_option", "empty_question", "invalid_passage", "passage_group"}


def test_missing_and_corrupt_assets(bundle, tmp_path):
    _, _, _, raw = bundle
    asset = raw["questions"][50]["prompt"]["asset"]
    path = tmp_path / asset["file_path"]
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not an image")
    result, _, stats = validate(raw, tmp_path)
    assert stats["issues"]["invalid_image"] == 6
    assert result["questions"][50]["validation_status"] == "needs_review"


def test_wrong_digest_on_unregistered_source(bundle, tmp_path):
    path, db, _, _ = bundle
    with pytest.raises(PermissionError):
        run(path, "0"*64, runs=tmp_path / "out", database=db)
    assert not (tmp_path / "out").exists()
