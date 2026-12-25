CREATE TABLE papers (
    id TEXT PRIMARY KEY,
    exam TEXT, exam_year INTEGER, tier INTEGER,
    exam_date TEXT CHECK (exam_date IS NULL OR
        (date(exam_date, '+0 days') IS NOT NULL AND date(exam_date, '+0 days') = exam_date)),
    shift INTEGER CHECK (shift > 0), shift_label TEXT, language TEXT,
    total_questions INTEGER CHECK (total_questions > 0),
    duration_minutes INTEGER CHECK (duration_minutes > 0),
    positive_marks REAL CHECK (positive_marks > 0),
    negative_marks REAL CHECK (negative_marks >= 0),
    usage_type TEXT NOT NULL DEFAULT 'unassigned'
        CHECK (usage_type IN ('practice','reserved','unassigned')),
    completeness_status TEXT NOT NULL DEFAULT 'partial'
        CHECK (completeness_status IN ('partial','complete','verified')),
    difficulty TEXT CHECK (difficulty IN ('easy','moderate','hard')),
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;
CREATE INDEX paper_search ON papers(exam, exam_year, tier, usage_type);

CREATE TABLE paper_sections (
    id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers,
    position INTEGER NOT NULL CHECK (position > 0),
    name TEXT NOT NULL, subject TEXT,
    duration_minutes REAL CHECK (duration_minutes > 0),
    total_questions INTEGER CHECK (total_questions > 0),
    UNIQUE (paper_id, position), UNIQUE (id, paper_id)
) STRICT;

CREATE TABLE topics (
    id TEXT PRIMARY KEY CHECK (length(id)>0),
    subject TEXT NOT NULL, name TEXT NOT NULL CHECK (length(trim(name))>0),
    parent_id TEXT CHECK (parent_id <> id),
    UNIQUE (id, subject),
    FOREIGN KEY (parent_id, subject) REFERENCES topics(id, subject)
) STRICT;
CREATE UNIQUE INDEX canonical_topic ON topics(subject, coalesce(parent_id,''), trim(name) COLLATE NOCASE);

CREATE TABLE passages (
    id TEXT PRIMARY KEY, paper_id TEXT REFERENCES papers,
    content TEXT, passage_type TEXT,
    images_json TEXT CHECK (json_valid(images_json) AND json_type(images_json)='array' OR images_json IS NULL),
    UNIQUE (id, paper_id)
) STRICT;

CREATE TABLE duplicate_groups (id TEXT PRIMARY KEY) STRICT;

CREATE TABLE questions (
    id TEXT PRIMARY KEY, paper_id TEXT REFERENCES papers,
    section_id TEXT CHECK (section_id IS NULL OR paper_id IS NOT NULL),
    question_number INTEGER CHECK (question_number > 0),
    section_question_number INTEGER CHECK (section_question_number > 0),
    official_question_id TEXT, subject TEXT,
    topic_id TEXT REFERENCES topics, passage_id TEXT REFERENCES passages,
    question TEXT, question_type TEXT,
    correct_option INTEGER CHECK (correct_option BETWEEN 1 AND 4),
    difficulty TEXT CHECK (difficulty IN ('easy','moderate','hard')),
    difficulty_source TEXT, estimated_time_seconds INTEGER CHECK (estimated_time_seconds > 0),
    solution TEXT, shortcut TEXT,
    marks REAL CHECK (marks > 0), negative_marks REAL CHECK (negative_marks >= 0),
    answer_key_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (answer_key_status IN ('unverified','publisher_key','official_key',
            'independently_verified','disputed','cancelled')),
    validation_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (validation_status IN ('pending','auto_validated','verified','needs_review','rejected')),
    classification_confidence REAL CHECK (classification_confidence BETWEEN 0 AND 1),
    extraction_method TEXT, content_hash TEXT CHECK (length(trim(content_hash))>0),
    duplicate_of TEXT REFERENCES questions CHECK (duplicate_of <> id),
    duplicate_group_id TEXT REFERENCES duplicate_groups,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (paper_id, question_number), UNIQUE (section_id, section_question_number),
    FOREIGN KEY (section_id, paper_id) REFERENCES paper_sections(id, paper_id),
    FOREIGN KEY (topic_id, subject) REFERENCES topics(id, subject),
    FOREIGN KEY (passage_id, paper_id) REFERENCES passages(id, paper_id),
    FOREIGN KEY (id, correct_option) REFERENCES options(question_id, option_number)
        DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE INDEX by_topic ON questions(subject, topic_id, difficulty);
CREATE INDEX by_passage ON questions(passage_id);
CREATE INDEX by_hash ON questions(content_hash);
CREATE INDEX by_duplicate ON questions(duplicate_of);
CREATE INDEX by_group ON questions(duplicate_group_id);

CREATE TABLE options (
    question_id TEXT NOT NULL REFERENCES questions,
    option_number INTEGER NOT NULL CHECK (option_number BETWEEN 1 AND 4),
    option_text TEXT, image_path TEXT,
    CHECK (length(trim(coalesce(option_text,'')))>0 OR length(trim(coalesce(image_path,'')))>0),
    PRIMARY KEY (question_id, option_number)
) STRICT;

CREATE TABLE source_files (
    id TEXT PRIMARY KEY, filename TEXT NOT NULL, file_path TEXT NOT NULL,
    source_type TEXT, publisher TEXT, file_hash TEXT NOT NULL UNIQUE CHECK (length(trim(file_hash))>0),
    page_count INTEGER CHECK (page_count > 0),
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;

CREATE TABLE question_sources (
    id TEXT PRIMARY KEY, question_id TEXT NOT NULL REFERENCES questions,
    source_file_id TEXT NOT NULL REFERENCES source_files,
    source_page INTEGER CHECK (source_page > 0),
    source_page_end INTEGER CHECK (source_page_end > 0 AND source_page_end >= source_page),
    source_question_number TEXT, answer_key_page INTEGER CHECK (answer_key_page > 0),
    bounding_box_json TEXT CHECK (json_valid(bounding_box_json)), raw_text TEXT
) STRICT;
CREATE INDEX source_lookup ON question_sources(source_file_id, source_page);
CREATE INDEX question_provenance ON question_sources(question_id);

CREATE TABLE question_assets (
    id TEXT PRIMARY KEY, question_id TEXT NOT NULL REFERENCES questions,
    asset_type TEXT NOT NULL, file_path TEXT NOT NULL CHECK (length(trim(file_path))>0),
    display_order INTEGER NOT NULL CHECK (display_order >= 0),
    source_page INTEGER CHECK (source_page > 0),
    bounding_box_json TEXT CHECK (json_valid(bounding_box_json))
) STRICT;
CREATE INDEX asset_order ON question_assets(question_id, display_order);

CREATE TABLE question_tags (
    question_id TEXT NOT NULL REFERENCES questions, tag TEXT NOT NULL,
    PRIMARY KEY (question_id, tag)
) STRICT;

CREATE TABLE validation_issues (
    id TEXT PRIMARY KEY, question_id TEXT REFERENCES questions,
    issue_type TEXT NOT NULL, description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved','dismissed')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;
CREATE INDEX issue_queue ON validation_issues(status, question_id);

CREATE TABLE answer_key_evidence (
    id TEXT PRIMARY KEY, question_id TEXT NOT NULL REFERENCES questions,
    source_file_id TEXT REFERENCES source_files,
    answer_option INTEGER CHECK (answer_option BETWEEN 1 AND 4),
    answer_key_type TEXT NOT NULL CHECK (answer_key_type IN
        ('official_key','publisher_key','independently_verified')),
    source_page INTEGER CHECK (source_page > 0), raw_answer TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;
CREATE INDEX evidence_lookup ON answer_key_evidence(question_id);

CREATE TABLE paper_attempts (
    id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers,
    attempt_id TEXT NOT NULL UNIQUE, started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    submitted_at TEXT, attempt_folder TEXT,
    status TEXT NOT NULL DEFAULT 'started' CHECK (status IN ('started','submitted','abandoned'))
) STRICT;
CREATE INDEX paper_exposure ON paper_attempts(paper_id, status);

-- UNION visits each protected ID once, including cycles and reversed links.
CREATE VIEW practice_questions AS
WITH RECURSIVE blocked(id) AS (
    SELECT q.id FROM questions q LEFT JOIN papers p ON q.paper_id=p.id
    WHERE p.usage_type IS NOT 'practice'
    UNION
    SELECT b.id FROM blocked x JOIN questions a ON a.id=x.id
    JOIN questions b ON b.duplicate_of=a.id OR b.id=a.duplicate_of
        OR b.duplicate_group_id=a.duplicate_group_id OR b.content_hash=a.content_hash
        OR b.passage_id=a.passage_id
)
SELECT q.* FROM questions q
WHERE q.id NOT IN (SELECT id FROM blocked)
    AND q.validation_status IN ('auto_validated','verified')
    AND q.answer_key_status IN ('publisher_key','official_key','independently_verified')
    AND q.correct_option IS NOT NULL
    AND (SELECT count(*) FROM options WHERE question_id=q.id)=4
    AND (length(trim(coalesce(q.question,'')))>0 OR EXISTS
        (SELECT 1 FROM question_assets WHERE question_id=q.id AND asset_type IN ('question','diagram','expression')))
    AND NOT EXISTS (SELECT 1 FROM validation_issues WHERE question_id=q.id AND status='open');
