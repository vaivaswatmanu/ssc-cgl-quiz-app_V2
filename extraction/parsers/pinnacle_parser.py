"""Ruled, text-layer Pinnacle 8th edition samples with Q.n. and Sol.n.(x)."""
import re

import pymupdf as pdf

from extraction.inspect_pdf import box
from .book_labels import exam_label, option_value
from .book_layout import rows
from .book_parser import line_text
from .shift_parser import extent

QUESTION = re.compile(r"Q\.(\d+)\.", re.I)
SOLUTION = re.compile(r"Sol\.\s*(\d+)\.\s*\(([A-Za-z1-9])\)(?:\s*(\([1-4]\)))?", re.I)
SITTING = re.compile(r"SSC (CGL|CHSL|CPO|MTS|GD) (20\d\d) Tier\s*-\s*(II|I|[12])", re.I)


def page_rows(page, columns):
    """Use the actual printed gutters, which are off-centre on three-column pages."""
    if abs(page.rect.width-596) > 2 or abs(page.rect.height-842) > 2:
        raise ValueError("Unexpected page size for the ruled Pinnacle layout")
    ignored, dividers, rules = set(), [], []
    for path in page.get_cdrawings():
        rect = pdf.Rect(path["rect"])
        if (rect.y0 >= 816 or (path["type"] == "f" and path["fill"] == (1., 1., 1.))):
            # Stroke bounds in the paint log can extend above the footer rule.
            ignored.add(path["seqno"])
            if path["type"] == "fs":
                ignored.add(path["seqno"]+1)
        if path["type"] == "s":
            if rect.height > 760 and rect.width < 1:
                dividers.append(rect.x0)
            if rect.width > 500 and rect.height < 1:
                rules.append(rect.y0)
    if (len(dividers) != columns-1 or len(rules) != 2
            or abs(min(rules)-23) > 1 or abs(max(rules)-817) > 1):
        raise ValueError(f"Unexpected column rules on page {page.number+1}")
    return rows(page, columns, (24.5, page.rect.height-815.8),
                dividers=sorted(dividers), ignored_paths=ignored)


def parse(doc, pages, key_pages, columns, chapter=None):
    """Ignore explanatory prose and take only the printed letter of each solution."""
    questions, evidence, headings = [], [], []
    active = header = None
    solutions = False
    for page in (*pages, *key_pages):
        for line in page_rows(doc[page-1], columns):
            text = line_text(line)
            size = line[0].get("size", 0)
            if size >= 15:
                if chapter and chapter.casefold() != text.casefold():
                    raise ValueError("Select one Pinnacle chapter")
                chapter = text
            if size >= 11.5:
                if page in key_pages:
                    # The end of one set of solutions can share a page with the
                    # questions of a different examination.
                    break
                if questions:
                    raise ValueError("Select one Pinnacle examination block")
                headings.append({"title": text, "source_page": page, "bbox": box(extent(line))})
                match = SITTING.fullmatch(text)
                if match:
                    header = {"exam": match[1].upper(), "exam_year": int(match[2]),
                              "tier": exam_label(text.replace(" - ", "-"))["tier"],
                              "header": text}
                continue
            if re.fullmatch(r"Solutions?\s*[:\-]*", text, re.I):
                active = None
                solutions = True
                continue
            sol = SOLUTION.match(text)
            if sol:
                active = None
                end = sol[0].count(" ") + 1
                evidence.append({"source_question_number": int(sol[1]), "raw_answer": sol[0],
                                 "printed_reference": sol[3],
                                 "answer_option": option_value(sol[2]), "answer_key_type": "publisher_key",
                                 "source_page": page, "bbox": box(extent(line[:end]))})
                continue
            if page in key_pages or solutions:
                continue
            anchor = QUESTION.fullmatch(line[0].get("text", ""))
            if anchor:
                active = {"source_question_number": int(anchor[1]), "lines": [], "exam_header": header}
                questions.append(active)
            if active:
                active["lines"].append(line)
    if not questions or not chapter:
        raise ValueError("Missing Pinnacle question labels or chapter name")
    return {"chapter": chapter, "headings": headings, "questions": questions, "evidence": evidence}
