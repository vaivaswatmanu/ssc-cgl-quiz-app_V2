"""One chapter at a time, with explicit question and optional answer page ranges."""
import re
from itertools import groupby

from extraction.inspect_pdf import box
from .book_labels import DATE, EXAM, SHIFT, TIER, exam_label, key_entries, option_value
from .book_layout import render_field, rows
from .shift_parser import extent

CHAPTER = re.compile(r"Chapter\s+(\d+)\b\s*[:.-]?\s*(.+)", re.I)
NUMBER = re.compile(r"(?:Q\.?)?(\d{1,4})\.", re.I)
OPTION = re.compile(r"\(([a-d1-4])\)|([a-d])[\).]", re.I)
KEY_TITLE = re.compile(r"(?:Answer\s*Keys?|Answers?|Solutions?|Answers? and Solutions?)\s*:?", re.I)


def line_text(line):
    return " ".join(i["text"] for i in line if "text" in i)


def parse(doc, pages, key_pages, columns, margins, chapter=None):
    """Keep state across columns and adjacent pages. Never span a chapter boundary."""
    questions, evidence, headings = [], [], []
    active = None
    keys = False
    for page in (*pages, *key_pages):
        if page in key_pages:
            keys = True
        for line in rows(doc[page-1], columns, margins):
            text = line_text(line)
            heading = CHAPTER.fullmatch(text)
            if heading:
                title = heading[2].strip()
                if ((chapter and chapter.casefold() != title.casefold())
                        or (headings and headings[0]["number"] != int(heading[1]))):
                    raise ValueError("Select question and key pages for one chapter only")
                chapter = title
                headings.append({"title": title, "number": int(heading[1]),
                                 "source_page": page, "bbox": box(extent(line))})
                continue
            if KEY_TITLE.fullmatch(text):
                keys = True
                continue
            if keys:
                if text:
                    evidence.extend(key_entries(line))
                continue
            anchor = NUMBER.fullmatch(line[0].get("text", ""))
            if anchor:
                active = {"source_question_number": int(anchor[1]), "lines": []}
                questions.append(active)
            if active is None:
                raise ValueError(f"Unrecognized leading content on page {page}. Check margins or page range.")
            active["lines"].append(line)
    if not questions or not chapter:
        raise ValueError("Expected numbered questions and a chapter heading or explicit chapter name")
    return {"chapter": chapter, "headings": headings, "questions": questions, "evidence": evidence}


def split(question):
    """Separate the printed tag, stem and choice cells before rendering anything."""
    cells = [[]]
    labels, tags, issues = [], [], []
    row_labels = []
    # In Spot the Error, numbered sentence fragments and choice values use
    # (1)...(4), while the actual option labels use (a)...(d).
    letters = any(OPTION.fullmatch(w["text"]) and w["text"].strip("().").isalpha()
                  for row in question["lines"] for w in row if "text" in w)
    for index, line in enumerate(question["lines"]):
        if index == 0:
            line = line[1:]
        if not line:
            continue
        text = line_text(line)
        if "kind" in line[0]:
            item = line[0]
            # A diagram can sit below a row containing several option markers.
            markers = [m for m in row_labels if m[1] <= item["bbox"][0]+1]
            target = markers[-1][0] if markers else len(cells)-1
            cells[target].append(item)
            continue
        match = EXAM.search(text)
        if match:
            start = text[:match.start()].count(" ")
            tag = line_text(line[start:])
            if (any(len(pattern.findall(tag)) > 1 for pattern in (EXAM, TIER, DATE, SHIFT))
                    or not DATE.search(tag)):
                issues.append("ambiguous_exam")
            tags.append(tag)
            line = line[:start]
        first_marker = True
        for word in line:
            marker = OPTION.fullmatch(word["text"])
            if marker and not (letters and marker[1] and marker[1].isdigit()):
                if first_marker:
                    row_labels = []
                    first_marker = False
                row_labels.append((len(cells), word["bbox"][0]))
                labels.append(option_value(marker[1] or marker[2]))
                cells.append([])
            else:
                cells[-1].append(word)
    if labels != [1, 2, 3, 4]:
        issues.append("option_order")
    if not all(cells):
        issues.append("empty_field")
    if len(tags) != 1:
        issues.append("missing_exam" if not tags else "ambiguous_exam")
    tag = exam_label(tags[0] if tags else "")
    header = question.get("exam_header")
    if header:
        if header["exam"] != tag["exam"] or tag["tier"] not in (None, header["tier"]):
            issues.append("inconsistent_exam")
        else:
            tag.update(header)
    return tag, cells, issues


def record(doc, question, cells, occurrence):
    """Return the intermediate display fields plus pending PNGs, never write here."""
    images, assets, fields = {}, [], []
    for i, cell in enumerate(cells):
        text, crops = render_field(doc, cell, i or None, occurrence, images)
        assets.extend(crops)
        fields.append(text)
    items = [item for line in question["lines"] for item in line]
    regions = [{"source_page": page, "column": col, "bbox": box(extent(list(group)))}
               for (page, col), group in groupby(items, lambda i: (i["source_page"], i["column"]))]
    paths = {a["option_number"]: a["file_path"] for a in assets if a["option_number"]}
    return {
        "source_question_number": question["source_question_number"],
        "source_page": regions[0]["source_page"], "source_page_end": regions[-1]["source_page"],
        "regions": regions, "question_type": "mcq", "question": fields[0], "options": fields[1:],
        "assets": assets, "images": [a["file_path"] for a in assets if not a["option_number"]],
        "option_images": [paths.get(i) for i in range(1, 5)], "passage_id": None, "solution": None,
        "extraction_method": "chapter_columns_v1",
    }, images
