"""Audit a layout or extract one approved chapter sample without changing the bank."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

import pymupdf as pdf

from extraction.book_match import bank_snapshot, identify_paper, match_original
from extraction.importers.shift_bundle import content_hash
from extraction.inspect_pdf import DATABASE, REPORTS, ROOT, SOURCES, write_json
from extraction.parsers import pinnacle_parser
from extraction.parsers.book_parser import line_text, parse, record, split
from extraction.validate_book import resolve_key, validate

RUNS = ROOT / "data" / "extractions"


def audit_summary(parsed, sizes, db):
    """Structural counts only. Never emit prompts, solution text, options or images."""
    evidence, problems, papers = {}, Counter(), Counter()
    for row in parsed["evidence"]:
        evidence.setdefault(row["source_question_number"], []).append(row)
    numbers = [q["source_question_number"] for q in parsed["questions"]]
    complete = tagged = keyed = spanning = references = 0
    for q in parsed["questions"]:
        tag, cells, issues = split(q)
        problems.update(issues)
        complete += len(cells) == 5 and all(cells) and "option_order" not in issues
        tagged += bool(tag["exam"] and tag["exam_date"] and tag["shift"])
        _, reason = identify_paper(db, tag)
        papers[reason or "practice_paper"] += 1
        rows = evidence.get(q["source_question_number"], [])
        _, _, problem = resolve_key(rows, None, sizes, [line_text(cell) for cell in cells[1:]])
        if problem:
            problems[problem] += 1
        else:
            keyed += 1
            references += bool(rows[0].get("printed_reference"))
        spanning += q["lines"][0][0]["source_page"] != q["lines"][-1][0]["source_page"]
    if len(set(numbers)) != len(numbers) or any(b != a+1 for a, b in zip(numbers, numbers[1:])):
        problems["question_sequence"] += 1
    return {"mode": "layout_audit", "questions": len(numbers), "four_choices": complete,
            "numeric_sittings": tagged, "across_pages": spanning, "publisher_keys": keyed,
            "confirmed_references": references, "paper_lookup": dict(papers),
            "issues": dict(problems), "content_exported": False}


def approved_records(doc, parsed, source, db, output):
    counts = Counter(q["source_question_number"] for q in parsed["questions"])
    allowed, withheld, accepted = [], [], set()
    pending, blocked = [], set()
    previous = None
    for q in parsed["questions"]:
        number = q["source_question_number"]
        first = q["lines"][0][0]
        issue = {"source_page": first["source_page"], "source_question_number": number, "withheld": True}
        tag, cells, problems = split(q)
        if number < 1 or counts[number] != 1:
            problems.append("ambiguous_number")
        if previous is not None and number != previous+1:
            problems.append("question_sequence")
        previous = number
        if "empty_field" in problems or "option_order" in problems:
            withheld.append({**issue, "issue_type": problems[0]})
            continue
        occurrence = f"P{first['source_page']:04d}-C{first['column']}-Q{number:04d}"
        display, images = record(doc, q, cells, occurrence)
        if len(images) != len({a["option_number"] for a in display["assets"]}):
            # A fragmented visual field cannot be represented by the v1 equality key.
            withheld.append({**issue, "issue_type": "split_visual"})
            continue
        display["content_hash"] = content_hash(display, None)
        paper, reason = identify_paper(db, tag)
        if problems:
            reason = problems[0]
        elif not reason:
            reason = match_original(db, display, paper, tag)
        if reason:
            blocked.add(display["content_hash"])
            withheld.append({**issue, "issue_type": reason})
            continue

        display.update(id=f"{source['file_hash']}-{occurrence}", chapter=parsed["chapter"],
                       exam_metadata=tag)
        pending.append((q, display, images, issue))

    # A duplicate tagged with an unallocated sitting can occur later in this very
    # sample, even when that sitting has no question rows in the bank yet.
    for q, display, images, issue in pending:
        if display["content_hash"] in blocked:
            withheld.append({**issue, "issue_type": "protected_duplicate"})
            continue
        for name, data in images.items():
            path = output / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(data)
        accepted.add(q["source_question_number"])
        allowed.append({"display": display, "lines": q["lines"],
                        "raw_text": "\n".join(line_text(line) for line in q["lines"])})

    return {"detected": sum(counts.values()), "questions": allowed, "withheld": withheld,
            "evidence": [e for e in parsed["evidence"] if e["source_question_number"] in accepted]}


def run(path, approved_digest, pages, key_pages=(), *, columns=2, margins=None,
        chapter=None, publisher=None, runs=None, database=DATABASE, layout="generic", audit=False):
    if not path.is_file() or path.suffix.lower() != ".pdf":
        raise ValueError("Select a single book PDF")
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if not audit and digest != approved_digest:
        raise PermissionError("The file does not match the approved sample")
    if layout not in ("generic", "pinnacle") or (layout == "pinnacle" and margins is not None):
        raise ValueError("Pinnacle uses the printed page rules. Use margins only with the generic layout.")
    if layout == "generic" and margins is None:
        margins = (30, 30)
    selected = [*pages, *key_pages]
    if (not pages or any(b != a+1 for a, b in zip(pages, pages[1:]))
            or selected != sorted(set(selected)) or columns not in (1, 2, 3)):
        raise ValueError("Use consecutive question pages, then distinct ordered key pages and 1-3 columns")
    runs = runs or (REPORTS if audit else RUNS)
    output = runs / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    with bank_snapshot(database, digest) as db, pdf.open(stream=data, filetype="pdf") as doc:
        if (doc.needs_pass or doc.is_repaired or not doc.is_pdf
                or selected[0] < 1 or selected[-1] > doc.page_count):
            raise ValueError("Check the selected PDF and 1-based page numbers")
        relative = path.resolve().relative_to(SOURCES) if path.resolve().is_relative_to(SOURCES) else path.name
        source = {"filename": path.name, "file_path": Path(relative).as_posix(),
                  "file_hash": digest, "page_count": doc.page_count, "publisher": publisher,
                  "source_type": "chapter_book", "pages": list(pages), "key_pages": list(key_pages)}
        if layout == "pinnacle":
            parsed = pinnacle_parser.parse(doc, pages, key_pages, columns, chapter)
        else:
            parsed = parse(doc, pages, key_pages, columns, margins, chapter)
        output.mkdir(parents=True)
        metadata = {
            "source": source, "pymupdf": pdf.VersionBind, "layout": layout,
            "columns": columns, "margins": list(margins) if margins else None,
            "page_sizes": {str(n): [round(doc[n-1].rect.width, 2), round(doc[n-1].rect.height, 2)]
                           for n in selected},
        }
        if audit:
            summary = audit_summary(parsed, metadata["page_sizes"], db)
            write_json(output / "layout.json", metadata)
            write_json(output / "summary.json", summary)
            return output, summary
        raw = {
            **metadata, "chapter": parsed["chapter"], "headings": parsed["headings"],
            **approved_records(doc, parsed, source, db, output),
        }
    write_json(output / "raw.json", raw)
    validated, issues, summary = validate(raw, output)
    write_json(output / "validated.json", validated)
    write_json(output / "issues.json", issues)
    write_json(output / "import_report.json", {"status": "not_attempted", "reason": "Chapter review only"})
    write_json(output / "summary.json", summary)
    return output, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--approved-practice-sha256", help="One explicitly approved practice sample only")
    mode.add_argument("--audit", action="store_true", help="Structural counts only, no content export")
    parser.add_argument("--layout", choices=("generic", "pinnacle"), default="generic")
    parser.add_argument("--pages", nargs="+", type=int, required=True, help="Consecutive 1-based question pages")
    parser.add_argument("--key-pages", nargs="+", type=int, default=(), help="Separate answer pages")
    parser.add_argument("--columns", type=int, choices=(1, 2, 3), default=2)
    parser.add_argument("--margins", nargs=2, metavar=("TOP", "BOTTOM"), type=float)
    parser.add_argument("--chapter", help="Reviewed title when the sample omits its heading")
    parser.add_argument("--publisher", help="Reviewed publisher name")
    args = parser.parse_args()
    pdf.TOOLS.mupdf_display_errors(False)
    pdf.TOOLS.mupdf_display_warnings(False)
    try:
        output, summary = run(args.source, args.approved_practice_sha256, args.pages, args.key_pages,
                              columns=args.columns, margins=args.margins,
                              chapter=args.chapter, publisher=args.publisher,
                              layout=args.layout, audit=args.audit)
    except (OSError, ValueError, sqlite3.Error, pdf.FileDataError, pdf.EmptyFileError) as exc:
        parser.error(str(exc))
    print(output)
    print(json.dumps(summary, indent=2))
    if summary["issues"]:
        report = "summary.json" if args.audit else "issues.json"
        raise SystemExit(f"Check {report} before using the sample.")


if __name__ == "__main__":
    main()
