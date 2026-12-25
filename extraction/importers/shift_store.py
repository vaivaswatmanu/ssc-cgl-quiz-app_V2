"""SQLite mapping for one shift. The caller owns the transaction."""
import json

from extraction.importers.shift_bundle import ImportRejected, content_hash


def bank_path(digest, relative):
    # Input paths were checked against the original question and option numbers.
    return f"assets/{digest}/{relative.removeprefix('assets/')}" if relative else None


def already_imported(db, bundle):
    source = db.execute("SELECT id FROM source_files WHERE file_hash=?", (bundle.digest,)).fetchone()
    if source:
        rows = db.execute("""
            SELECT q.id, q.paper_id FROM question_sources s
            JOIN questions q ON q.id=s.question_id
            WHERE s.source_file_id=? ORDER BY q.question_number
        """, source).fetchall()
        expected = [(q["id"], bundle.paper_id) for q in bundle.validated["questions"]]
        if rows != expected:
            raise ImportRejected("Source already registered with different or incomplete links")
        return True

    p = bundle.validated["paper"]
    conflict = db.execute("""
        SELECT 1 FROM papers WHERE id=? OR
        (exam=? AND tier=? AND exam_date=? AND (shift=? OR (shift IS NULL AND shift_label=?)))
    """, (bundle.paper_id, p["exam"], p["tier"], p["exam_date"], p["shift"], p["shift_label"]))
    if conflict.fetchone():
        raise ImportRejected("Sitting already exists under another source. Review before merging.")
    return False


def insert_paper(db, bundle):
    p = bundle.validated["paper"]
    paper_id = bundle.paper_id
    source = bundle.validated["source"]
    db.execute("""
        INSERT INTO source_files(id, filename, file_path, source_type, publisher, file_hash, page_count)
        VALUES (:file_hash, :filename, :file_path, :source_type, :publisher, :file_hash, :page_count)
    """, source)
    db.execute("""
        INSERT INTO papers(id, exam, exam_year, tier, exam_date, shift, shift_label, language,
            total_questions, duration_minutes, positive_marks, negative_marks, usage_type,
            completeness_status, notes)
        VALUES (:id, :exam, :exam_year, :tier, :exam_date, :shift, :shift_label, :language,
            :total_questions, :duration_minutes, :positive_marks, :negative_marks, 'unassigned',
            :completeness, :title)
    """, {**p, "id": paper_id, "completeness": "partial" if bundle.issues else "complete"})
    sections = {}
    for section in p["sections"]:
        subject = section["subject"]
        sections[subject] = f"{paper_id}-SEC{section['position']}"
        db.execute("""
            INSERT INTO paper_sections(id, paper_id, position, name, subject, total_questions)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (sections[subject], paper_id, section["position"], subject, subject, section["total_questions"]))
    for passage in bundle.validated["passages"]:
        db.execute("""
            INSERT INTO passages(id, paper_id, content, passage_type) VALUES (?, ?, ?, ?)
        """, (f"{paper_id}-{passage['id']}", paper_id, passage["content"], passage["passage_type"]))
    return sections


def insert_question(db, bundle, q, original, section_id, passage):
    qid, digest = q["id"], bundle.digest
    db.execute("""
        INSERT INTO questions(id, paper_id, section_id, question_number, section_question_number,
            subject, passage_id, question, question_type, correct_option, solution, answer_key_status,
            validation_status, extraction_method, content_hash)
        VALUES (:id, :paper_id, :section_id, :question_number, :section_question_number,
            :subject, :passage_id, :question, :question_type, :correct_option, :solution, :answer_key_status,
            :validation_status, :extraction_method, :content_hash)
    """, {**q, "paper_id": bundle.paper_id, "section_id": section_id,
          "passage_id": f"{bundle.paper_id}-{passage['id']}" if passage else None,
          "content_hash": content_hash(q, passage["content"] if passage else None)})
    db.executemany("""
        INSERT INTO options(question_id, option_number, option_text, image_path) VALUES (?, ?, ?, ?)
    """, [(qid, i, text, bank_path(digest, image))
          for i, (text, image) in enumerate(zip(q["options"], q["option_images"], strict=True), 1)])

    for index, asset in enumerate(q["assets"], 1):
        db.execute("""
            INSERT INTO question_assets(id, question_id, asset_type, file_path, display_order,
                                        source_page, bounding_box_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (f"{qid}-A{index}", qid, asset["asset_type"], bank_path(digest, asset["file_path"]),
              index, asset["source_page"], json.dumps(asset["bbox"])))

    for index, row in enumerate(q["answer_key_evidence"], 1):
        db.execute("""
            INSERT INTO answer_key_evidence(id, question_id, source_file_id, answer_option,
                                            answer_key_type, source_page, raw_answer)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (f"{qid}-K{index}", qid, digest, row["answer_option"], row["answer_key_type"],
              row["source_page"], row["raw_answer"]))

    bounds = {
        "question": q["bbox"], "prompt": original["prompt"]["bbox"],
        "options": [{"label": o["label_bbox"], "content": o["bbox"]} for o in original["options"]],
        "answer_key": [row["bbox"] for row in q["answer_key_evidence"]],
    }
    if passage:
        bounds["passage"] = {"page": passage["source_page"], "bbox": passage["bbox"]}
    db.execute("""
        INSERT INTO question_sources(id, question_id, source_file_id, source_page, source_page_end,
                                     source_question_number, answer_key_page, bounding_box_json, raw_text)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (f"{qid}-SRC", qid, digest, q["source_page"], q["source_page_end"],
          str(q["question_number"]), q["answer_key_page"], json.dumps(bounds), original["raw_text"]))


def insert_shift(db, bundle):
    sections = insert_paper(db, bundle)
    passages = {p["id"]: p for p in bundle.validated["passages"]}
    questions = bundle.validated["questions"]
    for q, original in zip(questions, bundle.raw["questions"], strict=True):
        insert_question(db, bundle, q, original, sections[q["subject"]], passages.get(q["passage_id"]))
    for i, issue in enumerate(bundle.issues, 1):
        qid = questions[issue["question_number"]-1]["id"]
        db.execute("""
            INSERT INTO validation_issues(id, question_id, issue_type, description, status)
            VALUES (?, ?, ?, ?, 'open')
        """, (f"{qid}-I{i}", qid, issue["issue_type"], issue["description"]))
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ImportRejected("Foreign key check failed")
    if db.execute("SELECT 1 FROM practice_questions WHERE paper_id=?", (bundle.paper_id,)).fetchone():
        raise ImportRejected("Unassigned paper incorrectly visible in practice")
    # Equal hashes connect occurrences through practice_questions without
    # merging them, even when the option order differs.
    return db.execute("""
        SELECT count(*) FROM questions q WHERE q.paper_id=? AND EXISTS
            (SELECT 1 FROM questions other WHERE other.content_hash=q.content_hash AND other.id<>q.id)
    """, (bundle.paper_id,)).fetchone()[0]
