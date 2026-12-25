"""Stage and import local ExamGOAL shifts. Reports contain metadata and counts only."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

import pymupdf as pdf

from database.init_db import DB, backup
from extraction.extract_shift import _write_bundle
from extraction.importers.shift_bundle import ImportRejected, load_bundle
from extraction.import_shift import import_bundle
from extraction.inspect_pdf import ROOT, SOURCES, write_json
from extraction.validate_shift import local_file

BATCHES = ROOT / "data" / "batches"


def new_run(parent):
    path = parent / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path.mkdir(parents=True)
    return path


def discover(inputs, sources):
    """Accept explicit files or year folders under the PDF root. Never traverse Books."""
    base = sources.resolve()
    files = set()
    for item in inputs:
        if item.is_dir() and item.parent.resolve() == base and item.name.isdigit():
            candidates = item.glob("*.pdf")
        elif item.is_file() and item.suffix.lower() == ".pdf":
            candidates = [item]
        else:
            raise ValueError("Select shift PDFs or individual year directories under SSC_PYQ")
        for path in candidates:
            relative = path.resolve().relative_to(base)
            if len(relative.parts) != 2 or not relative.parts[0].isdigit():
                raise ValueError("Expected a shift inside a year directory")
            files.add(relative.as_posix())
    if not files:
        raise ValueError("No shift PDFs found")
    return sorted(files)


def verify_grid(bundle, sources):
    """Cross-check the span parser against word boxes and the printed 20 by 5 grid."""
    raw = bundle.raw
    path = local_file(sources, raw["source"]["file_path"])
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != bundle.digest:
        raise ImportRejected("Source changed")
    with pdf.open(stream=data, filetype="pdf") as doc:
        words = doc[raw["answer_key_page"]-1].get_text("words")
    evidence = sorted(raw["evidence"], key=lambda row: row["question_number"])
    if len(evidence) != 100:
        raise ImportRejected("Review key count")
    for i, row in enumerate(evidence):
        x, y, right, bottom = row["bbox"]
        cell = sorted(w for w in words if x-1 <= (w[0]+w[2])/2 <= right+1
                      and y-1 <= (w[1]+w[3])/2 <= bottom+1)
        if (row["question_number"] != i+1 or [w[4] for w in cell] != [f"{i+1}.", str(row["answer_option"])]
                or (i % 5 and (abs(evidence[i-1]["bbox"][1]-y) > 2 or evidence[i-1]["bbox"][2] >= x))
                or (i >= 5 and (abs(evidence[i-5]["bbox"][0]-x) > 4 or evidence[i-5]["bbox"][3] >= y))):
            raise ImportRejected("Review key grid")


def checked_bundle(root, sources):
    bundle = load_bundle(root, sources)
    if bundle.issues:
        raise ImportRejected("Review extraction issues")
    verify_grid(bundle, sources)
    return bundle


def summarize(entries):
    return {"files": len(entries), "statuses": dict(Counter(e["status"] for e in entries)),
            "issues": dict(sum((Counter(e.get("issues", {})) for e in entries), Counter()))}


def review_code(exc):
    """Report known parser failures without copying arbitrary PDF text into a report."""
    if isinstance(exc, ImportRejected):
        return "grid_check" if str(exc).startswith("Review key") else "bundle_check"
    if isinstance(exc, ValueError):
        for prefix, code in (
            ("Unsupported continuation", "unsupported_continuation"),
            ("Unsupported question continuation", "unsupported_continuation"),
            ("Unsupported page geometry", "page_geometry"),
            ("Paper footer mismatch", "paper_footer"),
            ("Asset extends outside", "asset_bounds"),
            ("Unsupported section order", "section_order"),
            ("Unsupported cover", "cover"),
            ("Inconsistent date", "cover_metadata"),
            ("Expected a readable", "unreadable_pdf"),
        ):
            if str(exc).startswith(prefix):
                return code
    return type(exc).__name__


def extract(inputs, *, sources=SOURCES, database=DB, batches=BATCHES):
    files = discover(inputs, sources)
    with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        registered = {r[0] for r in db.execute("SELECT file_hash FROM source_files")}
    output = new_run(batches)
    seen, entries = set(), []
    for number, name in enumerate(files, 1):
        row = {"file": name, "index": number, "status": "review"}
        entries.append(row)
        try:
            data = local_file(sources, name).read_bytes()
            digest = row["sha256"] = hashlib.sha256(data).hexdigest()
            if digest in registered or digest in seen:
                row["status"] = "registered" if digest in registered else "duplicate"
                continue
            seen.add(digest)
            root = output / "staging" / f"{number:04d}"
            summary = _write_bundle(data, digest, Path(name), None, root)
            for key in ("questions", "options", "assets", "passages", "publisher_keys", "issues"):
                row[key] = summary[key]
            if summary["issues"]:
                continue
            bundle = checked_bundle(root, sources)
            row.update(status="ready", paper_id=bundle.paper_id,
                       raw_sha256=hashlib.sha256((root/"raw.json").read_bytes()).hexdigest())
        except (OSError, ValueError, IndexError, KeyError, TypeError, RuntimeError,
                pdf.FileDataError, pdf.EmptyFileError) as exc:
            row["issues"] = {review_code(exc): 1}
        finally:
            write_json(output / f"result-{number:04d}.json", row)
            if number % 10 == 0:
                print(f"Checked {number}/{len(files)}", flush=True)
    summary = summarize(entries)
    write_json(output / "manifest.json", {"version": 1, "entries": entries})
    write_json(output / "summary.json", summary)
    return output, summary


def import_batch(root, *, sources=SOURCES, database=DB, assets=ROOT/"assets", batches=BATCHES):
    manifest = json.loads(local_file(root, "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("version") != 1 or not isinstance(manifest.get("entries"), list):
        raise ValueError("Invalid batch manifest")
    output = new_run(batches)
    entries = []
    saved = None

    def before_first_write(path):
        nonlocal saved
        if saved is None:
            saved = backup(path)
        return saved

    for index, item in enumerate(manifest["entries"], 1):
        if item.get("status") != "ready":
            continue
        report = {"index": index, "status": "failed", "inserted": {}}
        entries.append(report)
        try:
            raw = local_file(root, f"staging/{index:04d}/raw.json")
            if item["index"] != index or hashlib.sha256(raw.read_bytes()).hexdigest() != item["raw_sha256"]:
                raise ImportRejected("Batch staging changed")
            bundle = checked_bundle(raw.parent, sources)
            if (bundle.digest != item["sha256"] or bundle.paper_id != item["paper_id"]
                    or bundle.raw["source"]["file_path"] != item["file"]):
                raise ImportRejected("Manifest and source differ")
            report.update(paper_id=bundle.paper_id, source_sha256=bundle.digest)
            report["status"] = import_bundle(bundle, database, assets, report, before_first_write)
        except ImportRejected as exc:
            report["error"] = str(exc)
        except (sqlite3.Error, OSError, ValueError, IndexError, KeyError, TypeError,
                RuntimeError, pdf.FileDataError, pdf.EmptyFileError) as exc:
            report["error"] = getattr(exc, "sqlite_errorname", type(exc).__name__)
        write_json(output / f"result-{index:04d}.json", report)
    summary = {**summarize(entries), "skipped": len(manifest["entries"])-len(entries),
               "inserted_questions": sum(e["inserted"].get("questions", 0) for e in entries),
               "matched_existing": sum(e.get("questions_with_exact_matches", 0) for e in entries),
               "backup": saved.name if saved else None}
    write_json(output / "import_report.json", {"batch": root.name, "entries": entries})
    write_json(output / "summary.json", summary)
    return output, summary


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    actions.add_parser("extract").add_argument("sources", nargs="+", type=Path)
    actions.add_parser("import").add_argument("batch", type=Path)
    args = cli.parse_args()
    pdf.TOOLS.mupdf_display_errors(False)
    pdf.TOOLS.mupdf_display_warnings(False)
    try:
        path, result = extract(args.sources) if args.action == "extract" else import_batch(args.batch)
    except (OSError, ValueError, sqlite3.Error, RuntimeError) as exc:
        cli.error(f"Check the inputs, bank and destination ({type(exc).__name__})")
    print(path)
    print(json.dumps(result, indent=2))
    if {"review", "failed"} & result["statuses"].keys():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
