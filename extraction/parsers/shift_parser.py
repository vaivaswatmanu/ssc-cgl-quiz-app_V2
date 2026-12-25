"""Coordinate parser for ExamGOAL English CGL Tier I booklets with a separate key."""
import hashlib
import re
from datetime import date

import pymupdf as pdf

from extraction.inspect_pdf import box
from .answer_key import read_key

SUBJECTS = ("English Comprehension", "General Awareness",
            "General Intelligence and Reasoning", "Quantitative Aptitude")
MONTHS = ("January February March April May June July August September October "
          "November December").split()
# A4 template, in points. The solution QR column starts to the right of the body.
LEFT, RIGHT, TOP, BOTTOM = 32, 503, 68, 760
MCQ = "MCQ (Single Correct Answer)"
REFER = "Refer to the passage above."


def text_spans(page):
    data = page.get_text("dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)
    return [{"text": s["text"].strip(), "bbox": box(s["bbox"]), "size": round(s["size"], 2),
             "font": s["font"]}
            for b in data["blocks"] for line in b["lines"] for s in line["spans"]
            if s["text"].strip()]


def cover(spans):
    labels = [s["text"] for s in spans]
    title = " ".join(s["text"] for s in spans if s["size"] > 30)
    match = re.fullmatch(r"SSC CGL Tier I - (\d+)(?:st|nd|rd|th) ([A-Za-z]+) (\d{4}) (Shift ([1-9]\d*))", title)
    if not match or "Exam" not in labels or "GOAL" not in labels:
        raise ValueError("Unsupported cover or publisher")
    day, month, year, shift_label, shift = match.groups()
    held = date(int(year), MONTHS.index(month) + 1, int(day))
    if (labels[labels.index("HELD ON")-1] != f"{held.day} {month[:3]} {year}"
            or labels[labels.index("QUESTIONS")-1] != "100"
            or labels[labels.index("LANGUAGE")-1] != "English"):
        raise ValueError("Inconsistent date, question count or language on cover")
    sections = [s for s in labels if s in SUBJECTS]
    counts = [following for label, following in zip(labels, labels[1:]) if label in SUBJECTS]
    if tuple(sections) != SUBJECTS or counts != ["25 questions"] * len(SUBJECTS):
        raise ValueError("Unsupported section order or counts")
    return {
        "title": title, "exam": "CGL", "tier": 1, "exam_date": held.isoformat(),
        "exam_year": None, "shift": int(shift), "shift_label": shift_label,
        "language": "English", "total_questions": 100, "duration_minutes": None,
        "positive_marks": None, "negative_marks": None,
        "sections": [{"position": i, "subject": s, "total_questions": 25}
                     for i, s in enumerate(sections, 1)],
    }


def graphics(page, top=TOP):
    # The watermark is tiled across the page, including outside the media box.
    # Reject tiles, wide horizontal dividers, page furniture and solution codes.
    for kind, bounds in page.get_bboxlog():
        x, y, right, bottom = bounds
        if kind not in ("fill-image", "fill-path", "stroke-path"):
            continue
        if not (LEFT <= x < right <= RIGHT and top <= y < bottom <= BOTTOM):
            continue
        if kind == "fill-image" and abs(right-x-225) < .1 and abs(bottom-y-142.5) < .1:
            continue
        yield {"kind": kind, "bbox": box(bounds)}


def extent(items):
    rect = pdf.Rect()
    for item in items:
        rect |= pdf.Rect(item["bbox"])
    return rect


class PageRenderer:
    """Use a single scale and clip per page, independent of earlier crops."""

    def __init__(self, page):
        self.page = page
        self.matrix = pdf.Matrix(3, 3)
        self.pixels = None

    def png(self, rect):
        if self.pixels is None:
            self.pixels = self.page.get_pixmap(matrix=self.matrix, alpha=False)
        region = (rect * self.matrix).irect
        if not pdf.IRect(self.pixels.irect).contains(region):
            raise ValueError("Asset extends outside the source page")
        crop = pdf.Pixmap(pdf.csRGB, region, False)
        crop.copy(self.pixels, region)
        return crop.tobytes("png")


def field(renderer, items, directory, name):
    """When glyphs are paths, keep the entire field together in its original order."""
    words = [i for i in items if "text" in i]
    lines = []
    for index, word in enumerate(words):
        if index and abs(word["bbox"][1] - words[index-1]["bbox"][1]) < 3:
            lines[-1] += " " + word["text"]
        else:
            lines.append(word["text"])
    text = "\n".join(lines) or None
    drawings = [i for i in items if "kind" in i]
    result = {"text": text, "bbox": box(extent(items)) if items else None, "asset": None}
    styled = text and re.search(r"\b(bold|underlined|italicised)\b", text, re.I)
    if not drawings and not styled:
        return result
    # A separate illustration below the prompt can be used alongside searchable text.
    separate = (name == "question" and words and drawings and not styled
                and all(i["kind"] == "fill-image" for i in drawings)
                and extent(words).y1 < extent(drawings).y0)
    if not separate:
        result["text"] = None
    rect = extent(drawings if separate else items) + (-1, -1, 1, 1)
    path = directory / f"{name}.png"
    path.parent.mkdir(exist_ok=True, parents=True)
    png = renderer.png(rect)
    with path.open("xb") as output:
        output.write(png)
    result["asset"] = {
        "file_path": f"assets/{directory.name}/{path.name}", "source_page": renderer.page.number+1,
        "bbox": box(rect), "sha256": hashlib.sha256(png).hexdigest(),
        "asset_type": "diagram" if separate else "question" if name == "question" else "option",
    }
    return result


def split_fields(renderer, spans, drawings, directory, labels=4):
    markers = [s for s in spans if re.fullmatch(r"\([1-4]\)", s["text"])
               and any(abs(s["bbox"][0]-x) < 1 for x in (34, 153.8, 273.7, 393.5))]
    markers.sort(key=lambda s: (s["bbox"][1], s["bbox"][0]))
    if [s["text"] for s in markers] != ["(1)", "(2)", "(3)", "(4)"][:labels]:
        return None, [], ["option_labels"]
    # Choices can occupy one, two or four rows. Fractions and images start up
    # to three points above their labels. Use the top left of each painted item.
    cells = [[] for _ in range(5)]
    issues = []
    for item in [s for s in spans if s not in markers] + drawings:
        x, y, _, _ = item["bbox"]
        index = 0
        for i, marker in enumerate(markers, 1):
            mx, my, _, _ = marker["bbox"]
            if y >= my-4 and x >= mx-1:
                index = i
        if index and x < markers[index-1]["bbox"][2]:
            issues.append("overlapping_label")
        cells[index].append(item)
    prompt = field(renderer, cells[0], directory, "question")
    options = []
    for i, marker in enumerate(markers, 1):
        options.append({"option_number": int(marker["text"][1]), "label_bbox": marker["bbox"],
                        **field(renderer, cells[i], directory, f"option_{i}")})
    return prompt, options, sorted(set(issues))


def continuation(page, leading, boundary, previous, output):
    """Only accept a lone fourth label beside one complete top-of-page image."""
    art = [a for a in graphics(page, top=66) if a["bbox"][1] < boundary]
    if (len(leading) != 1 or leading[0]["text"] != "(4)" or not previous
            or previous["source_page"] != page.number or len(previous["options"]) != 3
            or len(art) != 1 or art[0]["kind"] != "fill-image"):
        raise ValueError("Unsupported question continuation")
    label = leading[0]["bbox"]
    x, y, _, bottom = art[0]["bbox"]
    if abs(label[0]-34) > 1 or not label[2] < x or abs(label[1]-y) > 5 or bottom >= boundary:
        raise ValueError("Unsupported continuation geometry")
    directory = output / "assets" / f"Q{previous['question_number']:03d}"
    option = field(PageRenderer(page), art, directory, "option_4")
    previous["options"].append({"option_number": 4, "label_bbox": label,
                                "source_page": page.number+1, **option})
    previous["source_page_end"] = page.number+1
    previous["spans"].extend(leading)
    previous["raw_text"] += "\n(4)"


def parse(doc, output, selected=None):
    """Return source records and independent key evidence for a single PDF."""
    paper = cover(text_spans(doc[0]))
    questions, passages, evidence, sections = [], [], [], []
    subject = active = None
    position = 0
    key_page = None
    for page in doc.pages(1, doc.page_count):
        if page.rotation or abs(page.rect.width-595) > 1 or abs(page.rect.height-842) > 1:
            raise ValueError("Unsupported page geometry")
        spans = text_spans(page)
        if not any(s["bbox"][1] > BOTTOM and s["text"].startswith(paper["title"] + " ·")
                   for s in spans):
            raise ValueError(f"Paper footer mismatch on page {page.number+1}")
        body = [s for s in spans if LEFT <= s["bbox"][0] < RIGHT and TOP < s["bbox"][1] < BOTTOM]
        if any(s["text"] == "Answer Key" for s in body):
            key_page = page.number+1
            evidence = read_key(body, key_page, SUBJECTS, selected)
            break
        anchors = sorted([s for s in body if abs(s["bbox"][0]-34) < 1 and
                          (re.fullmatch(r"Q\d+\.", s["text"]) or s["text"] in SUBJECTS)],
                         key=lambda s: s["bbox"][1])
        if not anchors:
            raise ValueError(f"Unsupported continuation or layout on page {page.number+1}")
        leading = [s for s in body if s["bbox"][1] < anchors[0]["bbox"][1]-1]
        if leading:
            continuation(page, leading, anchors[0]["bbox"][1], questions[-1] if questions else None, output)
        renderer = PageRenderer(page)
        art = list(graphics(page))
        for i, anchor in enumerate(anchors):
            label = anchor["text"]
            if label in SUBJECTS:
                sections.append(label)
                subject, position, active = label, 0, None
                continue
            position += 1
            number = int(label[1:-1])
            if selected is not None and number not in selected:
                continue
            top = anchor["bbox"][1]
            end = anchors[i+1]["bbox"][1] if i+1 < len(anchors) else BOTTOM
            block = [s for s in body if top <= s["bbox"][1] < end]
            items = [s for s in block if s != anchor and s["text"] != MCQ]
            paths = [s for s in art if top < s["bbox"][1] < end]
            issues = []
            if sum(s["text"] == MCQ for s in block) != 1:
                issues.append("question_type")
            # Cloze and reading panels share a fixed inset. A block must precede
            # the prompt and be followed by explicit references to the passage.
            inset = [s for s in items if abs(s["bbox"][0]-42.6) < 1]
            panel = "\n".join(s["text"] for s in inset)
            traditional = items and items[0]["text"].startswith("In the following passage,")
            if traditional or (subject == SUBJECTS[0] and len(inset) >= 3
                               and items[:len(inset)] == inset and re.search(r"\bpassage\b", panel, re.I)):
                if inset:
                    active = f"P{number:03d}"
                    reading = not re.search(r"\bblanks?\b|_{2,}", panel, re.I)
                    passages.append({"id": active, "passage_type": "reading_comprehension" if reading else "cloze",
                                     "content": panel,
                                     "source_page": page.number+1, "bbox": box(extent(inset))})
                    items = [s for s in items if s not in inset]
                    paths = [s for s in paths if s["bbox"][1] > extent(inset).y1]
                else:
                    issues.append("passage_layout")
            elif items and items[0]["text"] == REFER:
                if active is None:
                    issues.append("missing_passage")
                items = items[1:]
            else:
                active = None
            directory = output / "assets" / f"Q{number:03d}"
            if directory.exists():
                directory = directory.with_name(f"{directory.name}_at_{len(questions)+1}")
            # An incomplete row stays invalid unless the next page supplies option 4.
            last_three = (i == len(anchors)-1 and
                          [s["text"] for s in items if re.fullmatch(r"\([1-4]\)", s["text"])]
                          == ["(1)", "(2)", "(3)"])
            prompt, options, problems = split_fields(renderer, items, paths, directory, 3 if last_three else 4)
            questions.append({
                "question_number": number, "subject": subject, "section_question_number": position,
                "source_page": page.number+1, "bbox": box(extent(block + paths)),
                "passage_id": active, "prompt": prompt, "options": options,
                "raw_text": "\n".join(s["text"] for s in block), "spans": block,
                "issues": issues + problems,
            })
    return {"paper": paper, "observed_sections": sections, "passages": passages,
            "questions": questions, "answer_key_page": key_page, "evidence": evidence}
