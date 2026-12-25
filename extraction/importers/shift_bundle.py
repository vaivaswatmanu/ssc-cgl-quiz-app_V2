"""Input checks and identity rules for a complete Phase 3 shift export."""
import hashlib
import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import pymupdf as pdf

from extraction.parsers.shift_parser import cover, text_spans
from extraction.validate_shift import local_file, match_key, read_bundle


class ImportRejected(ValueError):
    """Safe, content-free reason to include in a local import report."""


@dataclass
class ShiftBundle:
    root: Path
    raw: dict
    validated: dict
    issues: list
    summary: dict

    @property
    def digest(self):
        return self.validated["source"]["file_hash"]

    @property
    def paper_id(self):
        # This is the sitting date, independent of the recruitment cycle.
        p = self.validated["paper"]
        return f"{p['exam']}-T{p['tier']}-{p['exam_date']}-S{p['shift']}-EN"

    def assets(self):
        for q in self.validated["questions"]:
            yield from q["assets"]


def check_source(bundle, sources):
    source = bundle.validated["source"]
    path = local_file(sources, source["file_path"])
    if (path.suffix.lower() != ".pdf" or path.name != source["filename"]
            or source["publisher"] != "ExamGOAL" or source["source_type"] != "shift_pdf"):
        raise ImportRejected("Unexpected source metadata")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != bundle.digest:
        raise ImportRejected("Source PDF hash mismatch")
    with pdf.open(stream=data, filetype="pdf") as doc:
        if (not doc.is_pdf or doc.needs_pass or doc.is_repaired or doc.page_count != source["page_count"]
                or cover(text_spans(doc[0])) != bundle.validated["paper"]):
            raise ImportRejected("PDF cover or page count mismatch")


def check_records(bundle):
    if bundle.validated["sample_numbers"] is not None or bundle.summary["mode"] != "full":
        raise ImportRejected("Sample exports cannot be imported")
    if set(bundle.summary["issues"]) - {"source_wording", "ambiguous_key"}:
        raise ImportRejected("Structural issues in the extraction")
    for q, original in zip(bundle.validated["questions"], bundle.raw["questions"], strict=True):
        number = q["question_number"]
        if (not original["raw_text"].strip()
                or original["raw_text"] != "\n".join(s["text"] for s in original["spans"])
                or original["spans"][0]["text"] != f"Q{number}."):
            raise ImportRejected("Question provenance mismatch")
        # A conflict between individually valid entries stays disputed. An
        # unreadable value or a misaligned row cannot be stored as evidence.
        for row in q["answer_key_evidence"]:
            if match_key([row], q, q["answer_key_page"])[2]:
                raise ImportRejected("Invalid answer evidence")
        for asset in q["assets"]:
            option = asset["option_number"]
            name = f"option_{option}" if option else "question"
            allowed = ("option",) if option else ("question", "diagram")
            if (asset["file_path"] != f"assets/Q{number:03d}/{name}.png"
                    or asset["asset_type"] not in allowed):
                raise ImportRejected("Unexpected image path or type")


def load_bundle(root, sources):
    stage = "Cannot revalidate full extraction. Check JSON files and images."
    try:
        bundle = ShiftBundle(root, *read_bundle(root))
        check_records(bundle)
        stage = "Cannot verify source PDF. Check the path relative to SSC_PYQ."
        check_source(bundle, sources)
        return bundle
    except ImportRejected:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            RuntimeError, pdf.FileDataError, pdf.EmptyFileError) as exc:
        raise ImportRejected(stage) from exc


def normalized(value):
    return " ".join(unicodedata.normalize("NFC", value or "").split())


def content_hash(question, passage):
    """Exact duplicate key v1. Preserve case and powers, ignore choice order."""
    images = {a["option_number"]: a["sha256"] for a in question["assets"]}
    choices = sorted((normalized(text), images.get(i, ""))
                     for i, text in enumerate(question["options"], 1))
    fields = ["v1", normalized(passage), normalized(question["question"]),
              images.get(None, ""), choices]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()
