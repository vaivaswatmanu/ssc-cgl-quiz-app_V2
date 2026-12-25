"""Check a local Phase 3 bundle without writing to it or opening the PDF."""
import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath, PureWindowsPath

import pymupdf as pdf

from extraction.parsers.shift_parser import SUBJECTS, cover

# Findings from visual inspection belong only to the exact source bytes reviewed.
SOURCE_NOTES = {
    "8bf79ebb5a1484732c9d8076e4fa6d0c6083711e2aa21e893722394a1c08d937": {
        99: "The printed conditional sentence ends without asking what to calculate. "
            "Check the original SSC wording before use."
    }
}


def valid_box(bounds):
    return (isinstance(bounds, list) and len(bounds) == 4
            and all(type(n) in (int, float) for n in bounds)
            and 0 <= bounds[0] < bounds[2] <= 596 and 0 <= bounds[1] < bounds[3] <= 843)


def local_file(root, relative):
    """Accept portable paths to regular files inside one trusted directory."""
    rel = PurePosixPath(relative)
    if (not rel.parts or rel.is_absolute() or PureWindowsPath(relative).drive
            or ":" in relative or "\\" in relative or ".." in rel.parts
            or rel.as_posix() != relative):
        raise ValueError("Invalid relative file path")
    path = root.resolve() / rel
    if path.resolve() != path or not path.is_file():
        raise ValueError("Missing or redirected input file")
    return path


def valid_image(root, asset, page):
    try:
        path = local_file(root, asset["file_path"])
        if (not asset["file_path"].startswith("assets/")
                or page != asset["source_page"] or not valid_box(asset["bbox"])):
            return False
        data = path.read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n") or hashlib.sha256(data).hexdigest() != asset["sha256"]:
            return False
        pix = pdf.Pixmap(data)
        return pix.width > 1 and pix.height > 1 and not pix.is_unicolor
    except (OSError, ValueError, RuntimeError, pdf.FileDataError):
        return False


def check_passages(raw):
    """Validate each cloze group against the numbered blanks, across pages."""
    problems = set()
    ids = Counter(p["id"] for p in raw["passages"])
    for passage in raw["passages"]:
        pid = passage["id"]
        group = [q for q in raw["questions"] if q["passage_id"] == pid]
        # The numbered label and its underline may occupy adjacent PDF spans.
        blanks = re.findall(r"\((\d+)\)\s*_+", passage["content"])
        # Other layouts print the reference after the underline or as a bare
        # number. Only accept a uniform style with one explicit ID per blank.
        if not blanks:
            for style in (r"_+\s*\((\d+)\)", r"\[(\d+)\]\s*_+", r"\b(\d+)\s*_+"):
                numbers = re.findall(style, passage["content"])
                if numbers and len(numbers) == len(re.findall("_+", passage["content"])):
                    blanks = numbers
                    break
        targets = []
        for q in group:
            match = re.search(r"\bblank\s+(?:(?:number|no\.?)\s*)?[\[(]?(\d+)",
                              (q["prompt"] or {}).get("text") or "", re.I)
            targets.append(match[1] if match else None)
        if passage["passage_type"] == "reading_comprehension":
            aligned = (len(group) == 5 and not blanks and not any(targets)
                       and all("Refer to the passage above." in q["raw_text"] for q in group[1:]))
        else:
            aligned = (passage["passage_type"] == "cloze" and bool(blanks)
                       and targets == blanks and len(set(blanks)) == len(blanks))
        if (not group or not aligned or ids[pid] != 1
                or passage["source_page"] != group[0]["source_page"]
                or not valid_box(passage["bbox"])
                or any(q["subject"] != group[0]["subject"] or
                       q["question_number"] != group[0]["question_number"]+i
                       for i, q in enumerate(group))):
            problems.add(pid)
    return problems


def match_key(rows, q, key_page):
    if len(rows) != 1:
        return None, "disputed" if rows else "unverified", "ambiguous_key" if rows else "missing_key"
    row = rows[0]
    value = row["answer_option"]
    if (type(value) is not int or not 1 <= value <= 4 or row["subject"] != q["subject"]
            or row["source_page"] != key_page or not valid_box(row["bbox"])
            or row["question_number"] != q["question_number"]
            or row["raw_answer"] != f"{q['question_number']}. {value}"
            or row["answer_key_type"] != "publisher_key"):
        return None, "unverified", "invalid_key"
    return value, "publisher_key", None


def validate(raw, root):
    source, paper = raw["source"], raw["paper"]
    questions = raw["questions"]
    expected = raw["sample_numbers"] if raw["sample_numbers"] is not None else list(range(1, 101))
    numbers = [q["question_number"] for q in questions]
    key_page = raw["answer_key_page"]
    issues, records = [], []
    evidence = defaultdict(list)
    for row in raw["evidence"]:
        evidence[row["question_number"]].append(row)

    def report(code, q=None, detail=None):
        issues.append({"issue_type": code, "question_number": q and q["question_number"],
                       "source_page": q and q["source_page"], "description": detail or code.replace("_", " ")})

    if (paper != cover(raw["cover_spans"]) or tuple(raw["observed_sections"]) != SUBJECTS
            or not re.fullmatch("[a-f0-9]{64}", source["file_hash"])):
        report("inconsistent_metadata")
    if not key_page or not 1 < key_page <= source["page_count"]:
        report("invalid_key_page")
    if numbers != expected or not expected:
        report("question_sequence", detail=f"Missing {sorted(set(expected)-set(numbers))}, "
               f"unexpected {sorted(set(numbers)-set(expected))}. Check order and duplicates.")
    if set(evidence) - set(expected):
        report("unexpected_key")
    bad_groups = check_passages(raw)
    if bad_groups:
        report("passage_group", detail=", ".join(sorted(bad_groups)))
    passages = {p["id"]: p for p in raw["passages"]}
    paper_issue = bool(issues)
    notes = SOURCE_NOTES.get(source["file_hash"], {})
    for q in questions:
        n, page, pid = q["question_number"], q["source_page"], q["passage_id"]
        before = len(issues)
        for code in q["issues"]:
            report(code, q)
        if n in notes:
            report("source_wording", q, notes[n])
        if (not 1 <= n <= 100 or q["subject"] != SUBJECTS[(n-1)//25]
                or q["section_question_number"] != (n-1) % 25 + 1):
            report("section_position", q)
        if type(page) is not int or not 1 < page < (key_page or 0) or not valid_box(q["bbox"]):
            report("invalid_source", q)
        if "\ufffd" in q["raw_text"]:
            report("damaged_text", q)
        if pid is not None and (pid not in passages or pid in bad_groups):
            report("invalid_passage", q)
        options = q["options"]
        labels = [o["label_bbox"] for o in options]
        end = q.get("source_page_end", page)
        pages = [o.get("source_page", page) for o in options]
        if (end not in (page, page+1) or end >= (key_page or 0)
                or pages != [page, page, page, end]
                or (end != page and not options[-1]["asset"])):
            report("option_pages", q)
        ordered = ([o["option_number"] for o in options] == [1, 2, 3, 4]
                   and all(valid_box(b) for b in labels)
                   and all((pages[j], a[1], a[0]) < (pages[j+1], b[1], b[0])
                           for j, (a, b) in enumerate(zip(labels, labels[1:]))))
        if not ordered:
            report("option_order", q)
        prompt = q["prompt"] or {"text": None, "asset": None}
        assets = []
        for i, field in enumerate([prompt, *options]):
            asset = field["asset"]
            if asset:
                assets.append({**asset, "option_number": i or None})
                if not valid_image(root, asset, end if i == 4 else page):
                    report("invalid_image", q, asset["file_path"])
            if not (field["text"] or "").strip() and not asset:
                report("empty_option" if i else "empty_question", q)
            if not valid_box(field.get("bbox")):
                report("invalid_field_box", q)
        answer, status, problem = match_key(evidence[n], q, key_page)
        if problem:
            report(problem, q)
        if not ordered:
            answer, status = None, "unverified"
        records.append({
            "id": f"{source['file_hash']}-Q{n:03d}", "question_number": n,
            "section_question_number": q["section_question_number"], "subject": q["subject"],
            "question_type": "mcq", "question": prompt["text"], "passage_id": pid,
            "images": [prompt["asset"]["file_path"]] if prompt["asset"] else [],
            "options": [o["text"] for o in options],
            "option_images": [o["asset"]["file_path"] if o["asset"] else None for o in options],
            "assets": assets, "correct_option": answer, "answer_key_status": status,
            "answer_key_evidence": evidence[n], "answer_key_page": key_page,
            "source_page": page, "source_page_end": end, "bbox": q["bbox"],
            "validation_status": "needs_review" if paper_issue or len(issues) > before else "auto_validated",
            "extraction_method": "examgoal_shift_v1", "solution": None,
        })
    result = {"source": source, "paper": paper, "sample_numbers": raw["sample_numbers"],
              "passages": raw["passages"], "questions": records}
    summary = {
        "mode": "sample" if raw["sample_numbers"] is not None else "full",
        "questions": len(records), "options": sum(len(q["options"]) for q in records),
        "sections": dict(Counter(q["subject"] for q in records)),
        "passages": len(passages), "assets": sum(len(q["assets"]) for q in records),
        "publisher_keys": sum(q["answer_key_status"] == "publisher_key" for q in records),
        "validation": dict(Counter(q["validation_status"] for q in records)),
        "issues": dict(Counter(i["issue_type"] for i in issues)),
        "unknown_metadata": [k for k, value in paper.items() if value is None],
    }
    return result, issues, summary


def read_bundle(root):
    """Regenerate the records and compare all saved outputs before use."""
    raw = json.loads(local_file(root, "raw.json").read_text(encoding="utf-8"))
    validated, issues, summary = validate(raw, root)
    for name, current in [("validated", validated), ("issues", issues), ("summary", summary)]:
        saved = json.loads(local_file(root, f"{name}.json").read_text(encoding="utf-8"))
        if json.dumps(current, sort_keys=True, allow_nan=False) != json.dumps(saved, sort_keys=True, allow_nan=False):
            raise ValueError(f"{name}.json differs from revalidation. Check assets, input and parser version.")
    return raw, validated, issues, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    root = parser.parse_args().run_directory
    try:
        _, _, issues, summary = read_bundle(root)
    except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
        parser.error(f"Cannot validate bundle ({type(exc).__name__}). Check files and parser version.")
    print(json.dumps(summary, indent=2))
    if any(i["issue_type"] != "source_wording" for i in issues):
        raise SystemExit("Structural issues require review.")


if __name__ == "__main__":
    main()
