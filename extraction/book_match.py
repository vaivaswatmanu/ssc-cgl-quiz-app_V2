"""Read-only occurrence matching. A printed chapter number never identifies a bank row."""
from contextlib import closing, contextmanager
import sqlite3

from extraction.importers.shift_bundle import normalized


@contextmanager
def bank_snapshot(database, digest):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN")
        blocked = db.execute("""
            SELECT 1 FROM source_files f
            LEFT JOIN question_sources s ON s.source_file_id=f.id
            LEFT JOIN practice_questions q ON q.id=s.question_id
            WHERE f.file_hash=? AND q.id IS NULL LIMIT 1
        """, (digest,)).fetchone()
        if blocked:
            raise PermissionError("Source has unknown or ineligible links")
        yield db


def identify_paper(db, tag):
    """Reject ambiguous dates, editions and shifts, including mixed usage."""
    rows = db.execute("""
        SELECT id, tier, usage_type FROM papers
        WHERE exam=:exam COLLATE NOCASE AND exam_date=:exam_date AND shift=:shift
          AND (:tier IS NULL OR tier IS NULL OR tier=:tier)
          AND (:exam_year IS NULL OR exam_year IS NULL OR exam_year=:exam_year)
    """, tag).fetchall()
    if len(rows) != 1:
        return None, "ambiguous_paper" if rows else "unknown_paper"
    if rows[0]["usage_type"] != "practice":
        return None, "protected_paper"
    return rows[0], None


def match_original(db, record, paper, tag):
    """Check all hash matches before considering even a unique practice occurrence."""
    matches = db.execute("""
        SELECT q.id, q.paper_id, q.question_number, q.subject, q.correct_option,
               q.answer_key_status, p.id AS eligible
        FROM questions q LEFT JOIN practice_questions p ON p.id=q.id
        WHERE q.content_hash=?
    """, (record["content_hash"],)).fetchall()
    if any(row["eligible"] is None for row in matches):
        return "protected_duplicate"
    candidates = [row for row in matches if row["paper_id"] == paper["id"]]
    if matches and not candidates:
        return "paper_mismatch"
    if len(candidates) > 1:
        return "ambiguous_original"
    if not candidates and (tag["tier"] is None or paper["tier"] is None):
        return "incomplete_metadata"
    original = candidates[0] if candidates else None
    record.update(paper_id=paper["id"], original_question_id=original and original["id"],
                  question_number=original and original["question_number"],
                  subject=original and original["subject"], original_answer=None)
    if original:
        # Options can move between the exam and the book. Keep both numberings.
        choice = db.execute("""
            SELECT option_text, image_path FROM options WHERE question_id=? AND option_number=?
        """, (original["id"], original["correct_option"])).fetchone()
        positions = [i for i, value in enumerate(record["options"], 1)
                     if value and not choice["image_path"]
                     and normalized(value) == normalized(choice["option_text"])]
        record["original_answer"] = {
            "answer_key_status": original["answer_key_status"],
            "original_option": original["correct_option"],
            "book_option": positions[0] if len(positions) == 1 else None,
        }
    return None
