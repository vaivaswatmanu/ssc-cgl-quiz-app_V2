"""Validate chapter occurrences, keeping publisher and original answers independent."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sqlite3

import pymupdf as pdf

from extraction.book_match import bank_snapshot, identify_paper, match_original
from extraction.importers.shift_bundle import content_hash
from extraction.inspect_pdf import DATABASE
from extraction.validate_shift import local_file


def valid_region(region, sizes):
    page = str(region["source_page"])
    if page not in sizes:
        return False
    width, height = sizes[page]
    x0, y0, x1, y1 = region["bbox"]
    return 0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height


def valid_asset(root, asset, sizes):
    try:
        data = local_file(root, asset["file_path"]).read_bytes()
        if (not valid_region(asset, sizes) or not data.startswith(b"\x89PNG\r\n\x1a\n")
                or hashlib.sha256(data).hexdigest() != asset["sha256"]):
            return False
        pix = pdf.Pixmap(data)
        return pix.width > 1 and pix.height > 1 and not pix.is_unicolor
    except (OSError, ValueError, RuntimeError, pdf.FileDataError):
        return False


def resolve_key(rows, original, sizes, options):
    if not rows:
        return None, "unverified", "missing_key"
    if len(rows) != 1:
        return None, "disputed", "ambiguous_key"
    value = rows[0]["answer_option"]
    if (type(value) is not int or not 1 <= value <= 4 or not valid_region(rows[0], sizes)
            or rows[0]["answer_key_type"] != "publisher_key"):
        return None, "unverified", "invalid_key"
    reference = rows[0].get("printed_reference")
    if reference and (len(options) != 4 or options[value-1] != reference):
        return None, "disputed", "reference_conflict"
    if original:
        if original["book_option"] is None:
            return None, "unverified", "answer_alignment"
        if value != original["book_option"]:
            return None, "disputed", "answer_conflict"
    return value, "publisher_key", None


def validate(raw, root):
    sizes = raw["page_sizes"]
    issues = list(raw["withheld"])
    evidence = defaultdict(list)
    for key in raw["evidence"]:
        evidence[key["source_question_number"]].append(key)
    records = []
    for entry in raw["questions"]:
        record = entry["display"].copy()
        n = record["source_question_number"]
        problems = []
        if record["original_question_id"] is None:
            problems.append("paper_only")
        if any(not valid_region(region, sizes) for region in record["regions"]):
            problems.append("invalid_region")
        if any(not valid_asset(root, asset, sizes) for asset in record["assets"]):
            problems.append("invalid_image")
        if "\ufffd" in entry["raw_text"]:
            problems.append("damaged_text")
        if (len(record["options"]) != 4 or len(record["option_images"]) != 4
                or not all(t or p for t, p in zip(record["options"], record["option_images"]))
                or not (record["question"] or record["images"])):
            problems.append("incomplete_mcq")
        rows = evidence[n]
        answer, status, problem = resolve_key(rows, record["original_answer"], sizes, record["options"])
        if problem:
            problems.append(problem)
        record.update(answer_key_evidence=rows, answer_key_page=rows[0]["source_page"] if len(rows) == 1 else None,
                      correct_option=answer, answer_key_status=status,
                      validation_status="needs_review" if problems else "auto_validated")
        records.append(record)
        issues.extend({"source_question_number": n, "source_page": record["source_page"],
                       "issue_type": code, "withheld": False} for code in problems)

    result = {"source": raw["source"], "chapter": raw["chapter"], "questions": records}
    summary = {
        "mode": "chapter_sample", "detected": raw["detected"], "questions": len(records),
        "withheld": len(raw["withheld"]),
        "matched_originals": sum(q["original_question_id"] is not None for q in records),
        "assets": sum(len(q["assets"]) for q in records),
        "publisher_keys": sum(q["answer_key_status"] == "publisher_key" for q in records),
        "validation": dict(Counter(q["validation_status"] for q in records)),
        "issues": dict(Counter(i["issue_type"] for i in issues)),
    }
    return result, issues, summary


def recheck(root, database=DATABASE):
    """Revalidate a private local bundle without reopening the PDF or updating SQLite."""
    def load(name):
        return json.loads(local_file(root, name + ".json").read_text(encoding="utf-8"))

    raw = load("raw")
    if raw["source"]["source_type"] != "chapter_book":
        raise ValueError("Expected a chapter extraction")
    with bank_snapshot(database, raw["source"]["file_hash"]) as db:
        for entry in raw["questions"]:
            saved = entry["display"]
            tag = saved["exam_metadata"]
            paper, reason = identify_paper(db, tag)
            current = {**saved, "content_hash": content_hash(saved, None)}
            if reason or match_original(db, current, paper, tag) or current != saved:
                raise ValueError("The paper, duplicate links or original answers have changed")
    validated, issues, summary = validate(raw, root)
    if (validated != load("validated") or issues != load("issues") or summary != load("summary")
            or "invalid_image" in summary["issues"]):
        raise ValueError("Chapter files differ from the validation results")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    try:
        summary = recheck(args.bundle)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        parser.error("Check the chapter files, bank eligibility and original answers.")
    print(json.dumps(summary, indent=2))
    if summary["issues"]:
        raise SystemExit("Review the saved issues before use.")


if __name__ == "__main__":
    main()
