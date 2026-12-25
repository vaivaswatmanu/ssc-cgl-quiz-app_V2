"""Inherit a reviewed chapter label only through a unique, eligible content match."""
from contextlib import closing
import json
import sqlite3

from database.init_db import backup, connect, DB
from extraction.batch import new_run
from extraction.inspect_pdf import write_json
from extraction.validate_book import recheck
from extraction.validate_shift import local_file
from .exchange import CATALOG, ELIGIBLE, EXPORTS, check_schema, write_label


def canonical(subject, chapter):
    label = chapter.strip().casefold()
    if label == "spot the error":
        label = "error spotting"
    matches = [(topic, child) for topic, names in CATALOG.get(subject, {}).items()
               for child in names if child.casefold() == label]
    return matches[0] if len(matches) == 1 else None


def inherit(root, *, database=DB, exports=EXPORTS, apply=False):
    recheck(root, database)
    data = json.loads(local_file(root, "validated.json").read_text(encoding="utf-8"))
    with closing(connect(database, existing=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        check_schema(db)
        allowed = {q["id"]: q for q in db.execute(ELIGIBLE)}
        labels = {}
        for q in data["questions"]:
            pair = canonical(q["subject"], data["chapter"])
            if not pair or q["validation_status"] != "auto_validated":
                continue
            key = q["original_question_id"]
            original = allowed.get(key)
            if (not original or q["paper_id"] != original["paper_id"] or q["subject"] != original["subject"]
                    or original["content_hash"] != q["content_hash"]):
                raise ValueError("Stale chapter link")
            labels[key] = {"id": key, "subject": q["subject"], "topic": pair[0], "subtopic": pair[1]}
        changes = sum(write_label(db, allowed[k], r, chapter=True) for k, r in labels.items())
        report = {"mode": "apply" if apply else "dry_run", "matches": len(labels), "changes": changes}
        if apply and changes:
            report["backup"] = backup(database).name
            db.commit()
        else:
            db.rollback()
    output = new_run(exports)
    write_json(output/"chapter_report.json", report)
    return output, report
