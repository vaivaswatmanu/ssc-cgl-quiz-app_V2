-- Existing whole-shift starts remain practice starts, including abandoned ones.
ALTER TABLE paper_attempts ADD COLUMN kind TEXT NOT NULL DEFAULT 'practice'
    CHECK (kind IN ('practice','original'));

CREATE TABLE custom_attempts (
    id TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL UNIQUE,
    started_at TEXT NOT NULL,
    submitted_at TEXT, attempt_folder TEXT,
    status TEXT NOT NULL DEFAULT 'started' CHECK (status IN ('started','submitted','abandoned'))
) STRICT;

-- A custom set may span papers. Persist the exact draw for grading and asset access.
CREATE TABLE custom_items (
    attempt_id TEXT NOT NULL REFERENCES custom_attempts(attempt_id),
    position INTEGER NOT NULL CHECK (position > 0),
    question_id TEXT NOT NULL REFERENCES questions,
    PRIMARY KEY (attempt_id, position), UNIQUE (attempt_id, question_id)
) STRICT;
CREATE INDEX custom_exposure ON custom_items(question_id);

CREATE TABLE paper_items (
    attempt_id TEXT NOT NULL REFERENCES paper_attempts(attempt_id),
    question_id TEXT NOT NULL REFERENCES questions,
    PRIMARY KEY (attempt_id, question_id)
) STRICT;
CREATE INDEX shift_exposure ON paper_items(question_id);

CREATE VIEW bank_attempts AS
    SELECT id, attempt_id, paper_id, kind, status, attempt_folder FROM paper_attempts
    UNION ALL
    SELECT id, attempt_id, NULL, 'custom', status, attempt_folder FROM custom_attempts;

-- Phase 5 stored only shift-level exposure. Count those starts conservatively.
CREATE VIEW question_starts AS
    SELECT attempt_id, question_id FROM custom_items
    UNION ALL SELECT attempt_id, question_id FROM paper_items
    UNION ALL SELECT a.attempt_id, q.id FROM paper_attempts a
        JOIN questions q ON q.paper_id=a.paper_id
        WHERE NOT EXISTS (SELECT 1 FROM paper_items i WHERE i.attempt_id=a.attempt_id);

CREATE TABLE allocation_targets (
    cycle TEXT PRIMARY KEY,
    practice_percent INTEGER NOT NULL CHECK (practice_percent BETWEEN 0 AND 100)
) STRICT;
INSERT INTO allocation_targets VALUES ('2026',40),('2025',60),('2024 and earlier',100);
