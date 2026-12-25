"""A shared, synthetic shift export for extraction and import tests."""
import hashlib
import json

import pymupdf as pdf
import pytest

from database.init_db import initialize
from extraction.extract_shift import run
from extraction.parsers.shift_parser import MCQ, REFER, SUBJECTS

TITLE = "SSC CGL Tier I - 3rd April 2024 Shift 2"


def put(page, x, y, text, size=10):
    page.insert_text((x, y), text, fontsize=size)


def booklet(path):
    with pdf.open() as doc:
        page = doc.new_page()
        put(page, 34, 55, "Exam")
        put(page, 34, 70, "GOAL")
        put(page, 34, 160, "SSC CGL Tier I - 3rd", 32)
        put(page, 34, 205, "April 2024 Shift 2", 32)
        for i, text in enumerate(["3 Apr 2024", "HELD ON", "100", "QUESTIONS", "English", "LANGUAGE"]):
            put(page, 34, 250+i*18, text)
        for i, subject in enumerate(SUBJECTS):
            put(page, 34, 460+i*30, subject)
            put(page, 320, 460+i*30, "25 questions")
        for n in range(1, 101):
            if n % 5 == 1:
                page = doc.new_page()
                put(page, 34, 825, TITLE + " · example", 8)
            y = 130 + ((n-1) % 5)*124
            if n % 25 == 1:
                put(page, 34, 94, SUBJECTS[(n-1)//25], 12)
            put(page, 34, y, f"Q{n}.")
            put(page, 70, y, MCQ, 8)
            put(page, 515, y+20, "Open solution", 6)
            if n == 5:
                put(page, 42.6, y+20, "In the following passage, fill (1)____ and (2)____.")
                put(page, 34, y+40, "Choose blank number 1.")
            elif n == 6:
                put(page, 34, y+20, REFER)
                put(page, 34, y+40, "Choose blank number 2.")
            elif n == 51:
                page.draw_circle((71, y+32), 8, fill=(0, 0, 0))
            else:
                put(page, 34, y+25, f"Prompt {n}")
            for j in range(4):
                x = [34, 273.7][j % 2]
                baseline = y+65+(j//2)*20
                put(page, x, baseline, f"({j+1})")
                if n == 51 or (n == 76 and j == 2):
                    page.draw_rect((x+18, baseline-7, x+27+j, baseline), fill=(0, 0, 0))
                else:
                    put(page, x+18, baseline, f"Choice {j+1}")
        page = doc.new_page()
        put(page, 34, 825, TITLE + " · example", 8)
        put(page, 34, 85, "Answer Key", 12)
        for i, subject in enumerate(SUBJECTS):
            put(page, 34, 110+i*150, subject)
            for j in range(25):
                n = i*25+j+1
                x, y = 40+(j%5)*102, 130+i*150+(j//5)*20
                # Deliberately draw value before label to test coordinate matching.
                put(page, x+26, y, str(1+n%4))
                put(page, x, y, f"{n}.")
        doc.save(path)


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    root = tmp_path_factory.mktemp("booklet")
    path = root / "wrong-year-2031.pdf"
    booklet(path)
    db = root / "test.db"
    initialize(db)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    out, summary = run(path, digest, True, root / "out", db)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    assert summary["issues"] == {}
    return path, db, out, json.loads((out / "raw.json").read_text(encoding="utf-8"))
