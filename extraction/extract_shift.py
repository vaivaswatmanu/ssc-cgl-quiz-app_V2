"""Extract one explicitly approved ExamGOAL CGL practice PDF. No imports or allocations."""
import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pymupdf as pdf

from extraction.inspect_pdf import DATABASE, ROOT, SOURCES, preview_allowed, write_json
from extraction.parsers.shift_parser import parse, text_spans
from extraction.validate_shift import validate

SAMPLE = [1, 2, 3, 21, 22, 23, 24, 25, 26, 60, 90, 99]
RUNS = ROOT / "data" / "extractions"


def run(path, approved_digest, full=False, runs=RUNS, database=DATABASE):
    if not path.is_file() or path.suffix.lower() != ".pdf":
        raise ValueError("Select a single PDF file.")
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != approved_digest or not preview_allowed(digest, database):
        raise PermissionError("Extraction blocked. Check the approved file and usage.")
    relative = path.resolve().relative_to(SOURCES) if path.resolve().is_relative_to(SOURCES) else path.name
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = runs / stamp
    selected = None if full else SAMPLE
    return output, _write_bundle(data, digest, Path(relative), selected, output)


def _write_bundle(data, digest, relative, selected, output):
    """Shared writer after file selection. Batch outputs stay in private staging."""
    with pdf.open(stream=data, filetype="pdf") as doc:
        if not doc.is_pdf or doc.needs_pass or doc.is_repaired or doc.page_count < 3:
            raise ValueError("Expected a readable, undamaged shift booklet.")
        output.mkdir(parents=True)
        source = {"filename": relative.name, "file_path": relative.as_posix(),
                  "file_hash": digest, "page_count": doc.page_count,
                  "publisher": "ExamGOAL", "source_type": "shift_pdf"}
        raw = {"source": source, "sample_numbers": selected, "pymupdf": pdf.VersionBind,
               "cover_spans": text_spans(doc[0]), **parse(doc, output, selected)}
    write_json(output / "raw.json", raw)
    validated, issues, summary = validate(raw, output)
    write_json(output / "validated.json", validated)
    write_json(output / "issues.json", issues)
    write_json(output / "import_report.json", {"status": "not_attempted", "reason": "Phase 3"})
    write_json(output / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--approved-practice-sha256", required=True)
    parser.add_argument("--full", action="store_true", help="Extract all questions after sample review")
    args = parser.parse_args()
    pdf.TOOLS.mupdf_display_errors(False)
    pdf.TOOLS.mupdf_display_warnings(False)
    try:
        output, summary = run(args.source, args.approved_practice_sha256, args.full)
    except (ValueError, OSError, sqlite3.Error, pdf.FileDataError, pdf.EmptyFileError) as exc:
        parser.error(str(exc))
    print(output)
    print(json.dumps(summary, indent=2))
    if set(summary["issues"]) - {"source_wording"}:
        raise SystemExit("Structural issues require review.")


if __name__ == "__main__":
    main()
