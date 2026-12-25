"""Content-free bank health, coverage and per-file review queue."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from database.init_db import DB
from extraction.batch import new_run
from extraction.classification.exchange import ELIGIBLE, check_schema
from extraction.inspect_pdf import REPORTS, ROOT, write_json
from extraction.validate_shift import local_file


def run(batches=(), *, database=DB, assets=ROOT/"assets", reports=REPORTS):
    review, coverage, latest = [], Counter(), {}
    for directory in batches:
        manifest = json.loads(local_file(directory, "manifest.json").read_text(encoding="utf-8"))
        for row in manifest["entries"]:
            latest[row["file"]] = (directory.name, row)
    for batch, row in latest.values():
        coverage[row["status"]] += 1
        if row["status"] == "review":
            review.append({"batch": batch, "index": row["index"], "file": row["file"],
                           "issues": row["issues"]})

    with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN")
        check_schema(db)
        stats = {"integrity": db.execute("PRAGMA integrity_check").fetchone()[0],
                 "foreign_key_errors": len(db.execute("PRAGMA foreign_key_check").fetchall())}
        for table in ("papers", "questions", "options", "passages", "question_assets",
                      "question_sources", "answer_key_evidence", "topics"):
            stats[table] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        stats["allocation"] = dict(db.execute("SELECT usage_type,count(*) FROM papers GROUP BY usage_type"))
        stats["validation"] = dict(db.execute("SELECT validation_status,count(*) FROM questions GROUP BY validation_status"))
        stats["key_status"] = dict(db.execute("SELECT answer_key_status,count(*) FROM questions GROUP BY answer_key_status"))
        stats["open_issues"] = dict(db.execute("""SELECT issue_type,count(*) FROM validation_issues
                                                  WHERE status='open' GROUP BY issue_type"""))
        stats["duplicate_groups_by_hash"] = db.execute("""SELECT count(*) FROM
            (SELECT content_hash FROM questions WHERE content_hash IS NOT NULL
             GROUP BY content_hash HAVING count(*)>1)""").fetchone()[0]
        stats["missing_options"] = db.execute("""SELECT count(*) FROM questions q WHERE
            (SELECT count(*) FROM options o WHERE o.question_id=q.id)<>4""").fetchone()[0]
        stats["missing_provenance"] = db.execute("""SELECT count(*) FROM questions q WHERE
            NOT EXISTS (SELECT 1 FROM question_sources s WHERE s.question_id=q.id)""").fetchone()[0]
        stats["missing_images"] = 0
        for file, in db.execute("""SELECT file_path FROM question_assets UNION
                                SELECT image_path FROM options WHERE image_path IS NOT NULL"""):
            try:
                if not file.startswith("assets/"):
                    raise ValueError("Invalid image path")
                with local_file(assets, file[7:]).open("rb") as stream:
                    if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                        raise ValueError("Invalid PNG")
            except (OSError, ValueError):
                stats["missing_images"] += 1
        eligible = list(db.execute(ELIGIBLE))
        ready = Counter(q["paper_id"] for q in eligible)
        stats["practice"] = {
            "available": len(eligible),
            "tagged": sum(q["topic_id"] is not None for q in eligible),
            "difficulty": dict(Counter(q["difficulty"] or "unrated" for q in eligible)),
            "difficulty_sources": dict(Counter(q["difficulty_source"] or "unknown" for q in eligible)),
        }
        papers = [dict(p, available=ready[p["id"]]) for p in db.execute("""
            SELECT p.id, p.usage_type, p.completeness_status, p.total_questions, count(q.id) AS imported,
                count(q.correct_option) AS keyed, count(DISTINCT q.question_number) AS numbered
            FROM papers p LEFT JOIN questions q ON q.paper_id=p.id GROUP BY p.id ORDER BY p.id""")]
        stats["paper_count_mismatches"] = sum(
            not (p["total_questions"] == p["imported"] == p["keyed"] == p["numbered"]) for p in papers)
        stats["protected_visible"] = sum(p["available"] for p in papers if p["usage_type"] != "practice")
        stats["batch_statuses"] = dict(coverage)
    output = new_run(reports)
    write_json(output/"papers.json", papers)
    write_json(output/"review.json", review)
    write_json(output/"summary.json", stats)
    return output, stats


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("batches", type=Path, nargs="*")
    output, stats = run(cli.parse_args().batches)
    print(output)
    print(json.dumps(stats, indent=2))
    if stats["integrity"] != "ok" or any(stats[k] for k in (
            "foreign_key_errors", "missing_options", "missing_images", "missing_provenance",
            "paper_count_mismatches", "protected_visible")):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
