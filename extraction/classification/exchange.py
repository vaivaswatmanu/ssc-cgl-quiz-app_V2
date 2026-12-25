"""Private answer-free exports and strict, non-overwriting classification imports."""
from collections import defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from database.init_db import DB, backup, connect, migration_history
from extraction.batch import new_run
from extraction.inspect_pdf import ROOT, write_json
from extraction.validate_shift import local_file

CATALOG = json.loads(Path(__file__).with_name("taxonomy.json").read_text(encoding="utf-8"))
# Previously exported batches are still replayable after the additive taxonomy update.
ORIGINAL_CATALOG_DIGEST = "eb254aeba74ca5a6ccc3133c33281ecf3ac813d06bf2cc96cad34ee2da8d73e6"
EXPORTS = ROOT / "data" / "classification"
# Keep incomplete passage groups out, just as in the Node practice selector.
ELIGIBLE = """
WITH ready AS MATERIALIZED (SELECT * FROM practice_questions)
SELECT q.*, p.content AS passage FROM ready q LEFT JOIN passages p ON p.id=q.passage_id
WHERE q.passage_id IS NULL OR NOT EXISTS (
  SELECT 1 FROM questions m WHERE m.passage_id=q.passage_id
  AND NOT EXISTS (SELECT 1 FROM ready r WHERE r.id=m.id))
ORDER BY q.paper_id, q.question_number, q.id
"""


def digest(value):
    blob = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(blob.encode()).hexdigest()


def check_schema(db):
    actual = db.execute("SELECT version, checksum FROM schema_migrations ORDER BY version")
    if [tuple(r) for r in actual] != migration_history():
        raise ValueError("Update the bank schema first")


def export_record(db, row, assets, output=None):
    """Use opaque local filenames. Never include solutions, examiner keys or raw PDF pages."""
    record = {k: row[k] for k in ("id", "subject", "question", "passage", "passage_id", "content_hash")}
    choices = db.execute("SELECT * FROM options WHERE question_id=? ORDER BY option_number", (row["id"],)).fetchall()
    record.update(options=[o["option_text"] for o in choices], images=[], option_images=[None]*4)
    for item in db.execute("SELECT * FROM question_assets WHERE question_id=? ORDER BY display_order,id", (row["id"],)):
        if item["asset_type"] not in ("option", "question", "diagram", "expression"):
            continue
        relative = item["file_path"]
        if not relative.startswith("assets/"):
            raise ValueError("Unexpected image reference")
        raw = local_file(assets, relative[7:]).read_bytes()
        if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Invalid bank PNG")
        name = "images/" + hashlib.sha256(raw).hexdigest() + ".png"
        if output and not (output/name).exists():
            (output/"images").mkdir(exist_ok=True)
            with (output/name).open("xb") as stream:
                stream.write(raw)
        if item["asset_type"] == "option":
            for idx, o in enumerate(choices):
                if o["image_path"] == relative:
                    record["option_images"][idx] = name
        else:
            record["images"].append(name)
    if (not record["question"] and not record["images"]) or any(
            o["image_path"] and not record["option_images"][i] for i, o in enumerate(choices)):
        raise ValueError("Unresolved image reference")
    return record


def partition(rows, size):
    groups = defaultdict(list)
    for row in rows:
        groups[("p", row["passage_id"]) if row["passage_id"] else ("q", row["id"])].append(row)
    chunk = []
    for group in groups.values():
        if chunk and len(chunk)+len(group) > size:
            yield chunk
            chunk = []
        chunk.extend(group)
    if chunk:
        yield chunk


def template(record):
    return {"id": record["id"], "subject": record["subject"], "topic": None, "subtopic": None,
            "difficulty": None, "confidence": None, "estimated_time_seconds": None, "tags": []}


def export_batches(*, database=DB, assets=ROOT/"assets", exports=EXPORTS, size=25, paper=None):
    if not 1 <= size <= 500:
        raise ValueError("Choose a batch size from 1 to 500")
    with closing(connect(database, existing=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        check_schema(db)
        rows = [q for q in db.execute(ELIGIBLE) if (paper is None or q["paper_id"] == paper)
                and all(q[k] is None for k in ("topic_id", "difficulty", "difficulty_source",
                                                "classification_confidence", "estimated_time_seconds"))]
        # Skip groups containing already classified members too.
        counts = {r[0]: r[1] for r in db.execute("SELECT passage_id,count(*) FROM questions GROUP BY passage_id")}
        selected = defaultdict(int)
        for q in rows:
            selected[q["passage_id"]] += 1
        rows = [q for q in rows if not q["passage_id"] or selected[q["passage_id"]] == counts[q["passage_id"]]]
        root = new_run(exports)
        batches = 0
        for batches, group in enumerate(partition(rows, size), 1):
            folder = root / f"{batches:04d}"
            folder.mkdir()
            questions = [export_record(db, q, assets, folder) for q in group]
            data = {"version": 1, "taxonomy": CATALOG, "questions": questions}
            write_json(folder/"questions.json", data)
            write_json(folder/"response_template.json",
                       {"batch_id": digest(data), "classifications": [template(q) for q in questions]})
        summary = {"batches": batches, "questions": len(rows), "includes_keys": False}
        write_json(root/"summary.json", summary)
        return root, summary


def validate_label(row, original, catalog=CATALOG):
    if (not isinstance(row, dict) or set(row) - set(template(original))
            or row.get("subject") != original["subject"] or row.get("id") != original["id"]):
        raise ValueError("Classification fields or subject do not match")
    options = catalog.get(row["subject"], {}).get(row.get("topic"), [])
    current = CATALOG.get(row["subject"], {}).get(row.get("topic"), [])
    if row.get("subtopic") not in options or row.get("subtopic") not in current:
        raise ValueError("Choose a canonical topic and subtopic")
    if row.get("difficulty") not in ("easy", "moderate", "hard"):
        raise ValueError("Invalid estimated difficulty")
    confidence = row.get("confidence")
    seconds = row.get("estimated_time_seconds")
    if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
        raise ValueError("Confidence must be between zero and one")
    if type(seconds) is not int or not 0 < seconds <= 86400:
        raise ValueError("Expected a positive solving time in seconds")
    tags = row.get("tags", [])
    if (not isinstance(tags, list) or any(not isinstance(tag, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,49}", tag) for tag in tags)
            or len(set(tags)) != len(tags)):
        raise ValueError("Expected unique lowercase tags")


def topic_id(db, subject, name, parent=None):
    found = db.execute("""SELECT id FROM topics WHERE subject=? AND parent_id IS ?
                          AND trim(name)=? COLLATE NOCASE""", (subject, parent, name)).fetchone()
    if found:
        return found[0]
    key = "topic-" + digest([subject, parent, name])[:24]
    db.execute("INSERT INTO topics(id,subject,name,parent_id) VALUES (?,?,?,?)", (key, subject, name, parent))
    return key


def write_label(db, record, row, chapter=False, *, difficulty_source="ai_estimate"):
    parent = topic_id(db, row["subject"], row["topic"])
    leaf = topic_id(db, row["subject"], row["subtopic"], parent)
    if chapter:
        if record["topic_id"] and record["topic_id"] != leaf:
            raise ValueError("Chapter conflicts with existing topic")
        if record["topic_id"]:
            return False
        db.execute("UPDATE questions SET topic_id=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (leaf, row["id"]))
        return True
    fields = ("topic_id", "difficulty", "difficulty_source", "classification_confidence", "estimated_time_seconds")
    prior = tuple(record[k] for k in fields)
    values = (leaf, row["difficulty"], difficulty_source, row["confidence"], row["estimated_time_seconds"])
    tags = {r[0] for r in db.execute("SELECT tag FROM question_tags WHERE question_id=?", (row["id"],))}
    if prior == values and tags.issuperset(row.get("tags", [])):
        return False
    if any(v is not None for v in prior):
        raise ValueError("Existing classification would change")
    db.execute("""UPDATE questions SET topic_id=?,difficulty=?,difficulty_source=?,
                  classification_confidence=?,estimated_time_seconds=?,updated_at=CURRENT_TIMESTAMP
                  WHERE id=?""", (*values, row["id"]))
    db.executemany("INSERT INTO question_tags(question_id,tag) VALUES (?,?)",
                   [(row["id"], tag) for tag in row.get("tags", []) if tag not in tags])
    return True


def import_labels(folders, *, database=DB, assets=ROOT/"assets", exports=EXPORTS, apply=False,
                  rule_estimates=False):
    """Validate all response batches in one transaction. A dry run always rolls back."""
    if not folders:
        raise ValueError("Select at least one batch")
    labels = {}
    with closing(connect(database, existing=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        check_schema(db)
        allowed = {q["id"]: q for q in db.execute(ELIGIBLE)}
        for folder in folders:
            data = json.loads(local_file(folder, "questions.json").read_text(encoding="utf-8"))
            response = json.loads(local_file(folder, "classifications.json").read_text(encoding="utf-8"))
            catalog = data["taxonomy"]
            if (data["version"] != 1 or (catalog != CATALOG and digest(catalog) != ORIGINAL_CATALOG_DIGEST)
                    or response.get("batch_id") != digest(data)
                    or set(response) != {"batch_id", "classifications"}):
                raise ValueError("Stale or mismatched batch")
            records = {r["id"]: r for r in data["questions"]}
            rows = response["classifications"]
            if (not isinstance(rows, list) or not rows or len(records) != len(data["questions"])
                    or len(rows) != len(records) or {r["id"] for r in rows} != set(records)):
                raise ValueError("Supply each batch ID exactly once")
            for row in rows:
                key = row["id"]
                if key in labels or key not in allowed or export_record(db, allowed[key], assets) != records[key]:
                    raise ValueError("Duplicate, changed or protected question")
                validate_label(row, records[key], catalog)
                labels[key] = row
        source = "rule_estimate" if rule_estimates else "ai_estimate"
        updated = sum(write_label(db, allowed[k], r, difficulty_source=source) for k, r in labels.items())
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Foreign key error")
        report = {"mode": "apply" if apply else "dry_run", "questions": len(labels),
                  "changes": updated, "unchanged": len(labels)-updated, "difficulty_source": source}
        if apply and updated:
            report["backup"] = backup(database).name
            db.commit()
        else:
            db.rollback()
    output = new_run(exports)
    write_json(output/"import_report.json", report)
    return output, report
