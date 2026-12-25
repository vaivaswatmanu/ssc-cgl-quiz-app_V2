"""ExamGOAL answer grid. Never use a response, option colour or position as a key."""
import re

from extraction.inspect_pdf import box


def read_key(spans, page_number, subjects, selected=None):
    """Pair each printed number with its adjacent value on the same baseline."""
    headings = [s for s in spans if s["text"] in subjects]
    evidence = []
    for label in spans:
        match = re.fullmatch(r"(\d+)\.", label["text"])
        if not match:
            continue
        number = int(match[1])
        if selected is not None and number not in selected:
            continue
        x, y, right, bottom = label["bbox"]
        above = [s for s in headings if s["bbox"][3] < y]
        heading = max(above, key=lambda s: s["bbox"][1], default=None)
        values = sorted((s for s in spans if right - .5 <= s["bbox"][0] < right + 35
                         and abs(y - s["bbox"][1]) < 2), key=lambda s: s["bbox"][0])
        value = " ".join(s["text"] for s in values)
        evidence.append({
            "question_number": number, "source_page": page_number,
            "subject": heading["text"] if heading else None,
            "bbox": box((x, y, values[-1]["bbox"][2] if values else right, bottom)),
            "raw_answer": f"{label['text']} {value}",
            "answer_option": int(value) if value in ("1", "2", "3", "4") else None,
            "answer_key_type": "publisher_key",
        })
    return evidence
