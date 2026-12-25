"""Printed examination labels and publisher keys, independent of question order."""
import re
from datetime import date

from extraction.inspect_pdf import box
from .shift_parser import MONTHS, extent

EXAM = re.compile(r"\bSSC\s+(CGL|CHSL|MTS|CPO|GD|JE|Stenographer)\b", re.I)
TIER = re.compile(r"\bTier[\s-]*(II|I|[12])\b", re.I)
DATE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[ /.-]+(\d{1,2}|[A-Za-z]+)[ /.,-]+(\d{4})\b", re.I)
SHIFT = re.compile(r"\b(?:shift[\s:-]*([1-9]\d?)|([1-9]\d?)(?:st|nd|rd|th)?\s*shift)\b", re.I)
KEY = re.compile(r"(?<!\S)(?:Q\.?\s*)?(\d{1,4})\s*[.):-]\s*(\([A-Za-z0-9]+\)|[A-Za-z0-9])(?=$|[\s,;])", re.I)
ALTERNATIVE = re.compile(r"\s*(?:or|and|/|,|&)\s*(\([a-d1-4]\)|[a-d1-4])(?=$|[\s,;])", re.I)


def exam_label(text):
    """Return only explicit metadata. Never derive the cycle from the sitting date."""
    exam, tier, held, shift = (pattern.search(text) for pattern in (EXAM, TIER, DATE, SHIFT))
    exam_date = None
    if held:
        day, month, year = held.groups()
        if month.isalpha():
            month = next((i for i, m in enumerate(MONTHS, 1)
                          if month.lower() in (m.lower(), m[:3].lower())), 0)
        try:
            exam_date = date(int(year), int(month), int(day)).isoformat()
        except ValueError:
            pass
    shift_label = shift[0] if shift else None
    if not shift and held:
        shift_label = text[held.end():].strip(" [](),-") or None
    return {
        "label": text, "exam": exam[1].upper() if exam else None,
        "tier": {"I": 1, "II": 2, "1": 1, "2": 2}.get(tier[1].upper()) if tier else None,
        "exam_year": None, "exam_date": exam_date,
        "shift_label": shift_label,
        "shift": int(shift[1] or shift[2]) if shift else None,
    }


def option_value(label):
    label = label.strip("()").lower()
    if label in ("a", "b", "c", "d"):
        return ord(label) - ord("a") + 1
    return int(label) if label in ("1", "2", "3", "4") else None


def key_entries(line):
    """Parse compact grids or the leading pair of a numbered solution only."""
    text = " ".join(item["text"] for item in line)
    matches = list(KEY.finditer(text))
    if not matches or matches[0].start():
        return
    if KEY.sub("", text).strip(" ,;"):
        # Do not mine a solution's explanation or worked steps for extra keys.
        matches = matches[:1]
    for match in matches:
        start = text[:match.start()].count(" ")
        end = text[:match.end()].count(" ") + 1
        entry = {"source_question_number": int(match[1]), "raw_answer": match[0],
                 "answer_option": option_value(match[2]), "answer_key_type": "publisher_key",
                 "source_page": line[0]["source_page"], "bbox": box(extent(line[start:end]))}
        yield entry
        alternative = ALTERNATIVE.match(text, match.end())
        if alternative:
            stop = text[:alternative.end()].count(" ") + 1
            yield {**entry, "answer_option": option_value(alternative[1]),
                   "raw_answer": text[match.start():alternative.end()],
                   "bbox": box(extent(line[start:stop]))}
