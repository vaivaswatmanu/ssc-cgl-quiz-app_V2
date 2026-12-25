import hashlib
import json
import sqlite3
from contextlib import closing

import pymupdf as pdf
import pytest

from database.init_db import initialize
from extraction.inspect_pdf import run


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "practice.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=500, height=700)
        for x in (30, 275):
            for y in range(80, 270, 30):
                page.insert_text((x, y), "Private synthetic sample")
        page.draw_line((0, 0), (100, 100))
        image = page.get_pixmap().tobytes("png")
        page = doc.new_page()
        page.insert_image(page.rect, stream=image)
        doc.save(path)
    return path


def read_layout(output):
    return json.loads((output / "0001" / "layout.json").read_text(encoding="utf-8"))["pages"]


def test_geometry_without_content(sample, tmp_path):
    original = sample.read_bytes()
    output, summary = run(sample, tmp_path / "out")
    assert summary["pages_checked"] == 2
    first, second = read_layout(output)
    assert first["page"] == 1 and first["likely_columns"] == 2
    assert len(first["text_blocks"][0]["bbox"]) == 4
    assert first["vector_paths"] > 0
    assert second["image_count"] == 1 and not second["text_layer"]
    assert not list(output.rglob("*.png"))
    for path in output.rglob("*"):
        if path.is_file():
            assert b"Private synthetic" not in path.read_bytes()
    assert sample.read_bytes() == original


def test_selected_pages(sample, tmp_path):
    out, _ = run(sample, tmp_path / "out", [2])
    assert [p["page"] for p in read_layout(out)] == [2]
    for invalid in [0, -1, 3]:
        _, stats = run(sample, tmp_path / "out", [invalid])
        assert stats["statuses"] == {"invalid_page": 1}


def test_batch_continues_after_bad_file(sample, tmp_path):
    (tmp_path / "bad.pdf").write_bytes(b"")
    (tmp_path / "copy.PDF").write_bytes(sample.read_bytes())
    out, stats = run(tmp_path, tmp_path / "out")
    assert stats["files"] == 3 and stats["statuses"]["ok"] == 2
    assert stats["duplicate_files"] == 1
    assert (out / "inventory.csv").exists()


def test_explicit_preview(sample, tmp_path):
    db = tmp_path / "test.db"
    initialize(db)
    digest = hashlib.sha256(sample.read_bytes()).hexdigest()
    reports = tmp_path / "out"
    with pytest.raises(ValueError):
        run(tmp_path, reports, [1], digest, db)
    with pytest.raises(ValueError):
        run(sample, reports, None, digest, db)
    with pytest.raises(PermissionError):
        run(sample, reports, [1], "wrong", db)
    out, _ = run(sample, reports, [1], digest, db)
    page, = read_layout(out)
    assert "Private synthetic" in page["sample_text"]
    assert (out / "0001" / page["render"]).read_bytes().startswith(b"\x89PNG")


@pytest.mark.parametrize("usage", ["reserved", "unassigned"])
def test_registered_protected_file(sample, tmp_path, usage):
    db = tmp_path / "test.db"
    initialize(db)
    digest = hashlib.sha256(sample.read_bytes()).hexdigest()
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("INSERT INTO papers(id,usage_type) VALUES ('p',?)", (usage,))
        conn.execute("INSERT INTO questions(id,paper_id) VALUES ('q','p')")
        conn.execute("INSERT INTO source_files(id,filename,file_path,file_hash) VALUES ('f','x','x',?)",
                     (digest,))
        conn.execute("INSERT INTO question_sources(id,question_id,source_file_id) VALUES ('s','q','f')")
    with pytest.raises(PermissionError):
        run(sample, tmp_path / "out", [1], digest, db)
    assert not list(tmp_path.rglob("*.png"))
