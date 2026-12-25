"""Read-only PDF layout diagnostics. Default reports contain no page text or pixels."""
import argparse
import csv
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pymupdf as pdf

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT.parent / "SSC_PYQ"
REPORTS = ROOT / "data" / "reports"
DATABASE = ROOT / "database" / "ssc_pyq.db"


def preview_allowed(digest, database):
    """An explicitly approved first sample may precede its Phase 4 registration."""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""
            SELECT p.usage_type FROM source_files f
            LEFT JOIN question_sources s ON s.source_file_id=f.id
            LEFT JOIN questions q ON q.id=s.question_id
            LEFT JOIN papers p ON p.id=q.paper_id
            WHERE f.file_hash=?
        """, (digest,))
        return all(status == "practice" for (status,) in rows)


def box(coords):
    return [round(value, 2) for value in coords]


def columns(lines, width):
    """Estimate from the number of lines crossing the gutter and overlapping rows."""
    left, right, crossing = [], [], 0
    for x0, y0, x1, y1 in lines:
        if x1 - x0 < width * 0.08:
            continue
        if x1 <= width * 0.52:
            left.append((y0, y1))
        elif x0 >= width * 0.48:
            right.append((y0, y1))
        else:
            crossing += 1
    paired = sum(any(t < (y0+y1)/2 < b for t, b in right) for y0, y1 in left)
    if min(len(right), paired) >= 4 and paired > crossing:
        return 2
    if crossing >= 3 or (len(left) >= 5 and not right):
        return 1
    return None


def describe(page, preview_dir=None):
    # Coordinates from PyMuPDF are in unrotated page points.
    data = page.get_text("dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)
    blocks, lines, chunks = [], [], []
    for block in data["blocks"]:
        if block["type"] != 0:
            continue
        count = 0
        for line in block["lines"]:
            text = "".join(s["text"] for s in line["spans"]).strip()
            if text:
                count += len(text)
                chunks.append(text)
                lines.append(line["bbox"])
        if count:
            blocks.append({"bbox": box(block["bbox"]), "characters": count})
    text = "\n".join(chunks)
    images = [box(img["bbox"]) for img in page.get_image_info()]
    number = page.number + 1
    info = {
        "page": number, "width": data["width"], "height": data["height"],
        "rotation": page.rotation, "text_layer": bool(text),
        "characters": sum(b["characters"] for b in blocks),
        "alphanumeric": sum(char.isalnum() for char in text),
        "replacement_chars": text.count("\ufffd"),
        "text_block_count": len(blocks), "text_blocks": blocks,
        "image_count": len(images), "image_boxes": images,
        "vector_paths": len(page.get_cdrawings()),
        "likely_columns": columns(lines, data["width"])
    }
    if preview_dir is not None:
        info["sample_text"] = text[:600]
        info["render"] = f"page-{number:04d}.png"
        scale = min(2.0, 2400 / max(page.rect.width, page.rect.height))
        page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False).save(
            str(preview_dir / info["render"]))
    return info


def write_json(path, obj):
    with path.open("x", encoding="utf-8") as out:
        json.dump(obj, out, ensure_ascii=False, indent=2)


def inspect_file(path, directory, selected=None, approved_digest=None, database=DATABASE):
    # Read one immutable snapshot so a preview always matches its approved bytes.
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    row = {"sha256": digest, "bytes": len(raw)}
    if approved_digest is not None:
        if not selected or approved_digest != digest or not preview_allowed(digest, database):
            raise PermissionError("Preview blocked. Check the approved file, pages and usage.")
    with pdf.open(stream=raw, filetype="pdf") as doc:
        if not doc.is_pdf or doc.needs_pass:
            return dict(row, status="locked_or_invalid")
        row.update(page_count=doc.page_count, repaired=bool(doc.is_repaired))
        numbers = sorted(set(selected)) if selected else range(1, doc.page_count + 1)
        if not numbers or numbers[0] < 1 or numbers[-1] > doc.page_count:
            return dict(row, status="invalid_page")
        directory.mkdir()
        preview = directory if approved_digest is not None else None
        pages = [describe(doc[n-1], preview) for n in numbers]
    write_json(directory / "layout.json", {**row, "pages": pages})
    return dict(row, status="ok", pages_checked=len(pages),
                pages_with_text=sum(p["text_layer"] for p in pages),
                sparse_pages=sum(p["alphanumeric"] < 30 for p in pages),
                pages_with_images=sum(bool(p["image_count"]) for p in pages),
                pages_with_vectors=sum(bool(p["vector_paths"]) for p in pages),
                replacement_chars=sum(p["replacement_chars"] for p in pages),
                likely_two_columns=sum(p["likely_columns"] == 2 for p in pages),
                layout=directory.name + "/layout.json")

def run(source, reports, selected=None, approved_digest=None, database=DATABASE):
    if source.is_dir():
        if selected or approved_digest:
            raise ValueError("Page selection and previews require a single PDF.")
        files = sorted(p for p in source.rglob("*") if p.suffix.lower() == ".pdf" and p.is_file())
        base = source
    else:
        files = [source] if source.is_file() and source.suffix.lower() == ".pdf" else []
        base = source.parent
    if not files:
        raise ValueError("No PDF files found.")
    if approved_digest is not None and (not selected or len(selected) > 5):
        raise ValueError("A practice preview requires 1 to 5 explicit page numbers.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = reports / stamp
    output.mkdir(parents=True)
    rows, seen = [], {}
    for index, path in enumerate(files, 1):
        relative = path.relative_to(base).as_posix()
        try:
            entry = inspect_file(path, output / f"{index:04d}", selected, approved_digest, database)
        except (RuntimeError, OSError, ValueError, pdf.FileDataError, pdf.EmptyFileError) as exc:
            if isinstance(exc, PermissionError) and approved_digest is not None:
                raise
            # Do not echo potentially sensitive PDF parser messages.
            entry = {"status": type(exc).__name__}
        if "sha256" in entry:
            entry["duplicate_of"] = seen.get(entry["sha256"])
            seen.setdefault(entry["sha256"], relative)
        rows.append({"file": relative, **entry})

    fields = list(dict.fromkeys(key for row in rows for key in row))
    with (output / "inventory.csv").open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    counts = Counter(row["status"] for row in rows)
    summary = {
        "files": len(rows), "statuses": dict(counts),
        "duplicate_files": sum(bool(r.get("duplicate_of")) for r in rows),
        "includes_previews": approved_digest is not None,
        "pymupdf": pdf.VersionBind,
        "folders": dict(Counter(Path(r["file"]).parent.as_posix() for r in rows))
    }
    for key in ("pages_checked", "pages_with_text", "sparse_pages", "pages_with_images",
                "pages_with_vectors", "likely_two_columns", "replacement_chars"):
        summary[key] = sum(r.get(key, 0) for r in rows)
    write_json(output / "summary.json", summary)
    return output, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="?", default=SOURCES)
    parser.add_argument("--pages", type=int, nargs="+", help="1-based pages in a single file")
    parser.add_argument("--approved-practice-sha256",
                        help="Explicitly authorize text samples and PNGs for a practice PDF only")
    args = parser.parse_args()
    pdf.TOOLS.mupdf_display_errors(False)
    pdf.TOOLS.mupdf_display_warnings(False)
    try:
        output, summary = run(args.source, REPORTS, args.pages, args.approved_practice_sha256)
    except (ValueError, PermissionError, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(output)
    print(json.dumps(summary, indent=2))
    if summary["statuses"].get("ok", 0) != summary["files"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
