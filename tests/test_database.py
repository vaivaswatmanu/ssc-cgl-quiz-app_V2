import sqlite3
import shutil
from pathlib import Path
from contextlib import closing

import pytest

from database.init_db import backup, connect, initialize, migration_history


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "test.db"
    initialize(path)
    with closing(connect(path)) as conn:
        with conn:
            conn.executemany("INSERT INTO papers(id,usage_type) VALUES (?,?)",
                             [("p","practice"), ("r","reserved"), ("u","unassigned")])
        yield conn


def add(db, key, paper="p", duplicate=None):
    db.execute("""INSERT INTO questions
        (id,paper_id,duplicate_of,question,correct_option,validation_status,answer_key_status)
        VALUES (?,?,?,'Sample',2,'auto_validated','official_key')""", (key,paper,duplicate))
    db.executemany("INSERT INTO options VALUES (?,?,?,NULL)",
                   [(key,i,str(i)) for i in range(1,5)])


def visible(db):
    return {r[0] for r in db.execute("SELECT id FROM practice_questions")}


def test_repeat_and_backup(tmp_path):
    path = tmp_path / "test.db"
    initialize(path)
    with closing(connect(path)) as db, db:
        assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        db.execute("INSERT INTO papers(id) VALUES ('saved')")
    initialize(path)
    with closing(connect(backup(path))) as db:
        assert db.execute("SELECT usage_type FROM papers").fetchone() == ("unassigned",)
        assert db.execute("SELECT version, checksum FROM schema_migrations ORDER BY version").fetchall() == migration_history()


def test_refuse_existing(tmp_path):
    path = tmp_path / "old.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE old(id)")
    before = path.read_bytes()
    with pytest.raises(ValueError):
        initialize(path)
    assert path.read_bytes() == before


def test_phase7_upgrade_preserves_starts_and_backup(tmp_path):
    scripts = tmp_path / "legacy"
    scripts.mkdir()
    shutil.copyfile(Path(__file__).parents[1] / "database/migrations/001_initial.sql",
                    scripts / "001_initial.sql")
    path = tmp_path / "shift.db"
    initialize(path, scripts)
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO papers(id, usage_type) VALUES ('p','practice')")
        add(db, "a")
        db.execute("INSERT INTO paper_attempts(id,paper_id,attempt_id,started_at) VALUES ('t','p','old','now')")
    initialize(path)
    initialize(path)
    with closing(connect(path)) as db:
        assert db.execute("SELECT kind, attempt_id FROM bank_attempts").fetchall() == [("practice", "old")]
        assert db.execute("SELECT * FROM question_starts").fetchall() == [("old", "a")]
        assert visible(db) == {"a"}
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    saved, = (tmp_path / "backups").glob("*.db")
    with closing(connect(saved)) as db:
        assert db.execute("SELECT count(*) FROM schema_migrations").fetchone() == (1,)
        assert db.execute("SELECT attempt_id FROM paper_attempts").fetchone() == ("old",)


@pytest.mark.parametrize("sql", [
    "INSERT INTO papers(id,usage_type) VALUES ('x','invalid')",
    "INSERT INTO papers(id,exam_date) VALUES ('x','2025-02-30')",
    "INSERT INTO questions(id,paper_id) VALUES ('x','unknown')",
    "UPDATE questions SET correct_option=0",
    "UPDATE questions SET answer_key_status='bad'",
    "UPDATE questions SET validation_status='bad'",
    "UPDATE options SET option_number=5",
    "UPDATE options SET option_text=NULL",
    "INSERT INTO questions(id,paper_id,question_number) VALUES ('x','p',1)",
    "INSERT INTO source_files(id,filename,file_path,file_hash) VALUES ('b','b','b','hash')"
])
def test_constraints_rollback(db, sql):
    with pytest.raises(sqlite3.IntegrityError), db:
        add(db,"a")
        db.execute("UPDATE questions SET question_number=1")
        db.execute("INSERT INTO source_files(id,filename,file_path,file_hash) VALUES ('a','a','a','hash')")
        db.execute(sql)
    assert db.execute("SELECT count(*) FROM questions").fetchone() == (0,)


@pytest.mark.parametrize("paper", ["r","u",None])
def test_protection(db,paper):
    add(db,"safe")
    add(db,"a")
    add(db,"b","p","a")
    add(db,"c",paper,"b")
    db.execute("UPDATE questions SET duplicate_of='c' WHERE id='a'")
    add(db,"d")
    db.execute("UPDATE questions SET content_hash='same' WHERE id IN ('a','d')")
    db.execute("INSERT INTO duplicate_groups VALUES ('group')")
    add(db,"e")
    db.execute("UPDATE questions SET duplicate_group_id='group' WHERE id IN ('d','e')")
    db.execute("INSERT INTO passages(id,paper_id) VALUES ('shared','p')")
    add(db,"f")
    db.execute("UPDATE questions SET passage_id='shared' WHERE id IN ('e','f')")
    assert visible(db)=={"safe"}


def test_eligibility(db):
    add(db,"a")
    assert visible(db)=={"a"}
    db.execute("UPDATE questions SET question=NULL")
    assert not visible(db)
    db.execute("INSERT INTO question_assets VALUES ('img','a','diagram','a.png',1,NULL,NULL)")
    db.execute("UPDATE options SET option_text=NULL,image_path='b.png' WHERE option_number=1")
    assert visible(db)=={"a"}
    db.execute("UPDATE questions SET answer_key_status='disputed'")
    assert not visible(db)
    db.execute("UPDATE questions SET answer_key_status='official_key'")
    db.execute("DELETE FROM options WHERE option_number=4")
    assert not visible(db)
