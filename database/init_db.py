"""Run from the project root with python -m database.init_db."""
import hashlib
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB = ROOT / "ssc_pyq.db"


def connect(path=DB, *, existing=False):
    if existing:
        path = Path(path).resolve().as_uri() + "?mode=rw"
    db = sqlite3.connect(path, timeout=10, uri=existing)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def backup(path=DB):
    path = Path(path).resolve(strict=True)
    out = path.parent / "backups"
    out.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = out / f"{path.stem}-{stamp}.db"
    target.touch(exist_ok=False)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
        with closing(connect(target)) as dest:
            source.backup(dest)
            if dest.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("Backup failed integrity check")
    return target


def migration_history(migrations=ROOT / "migrations"):
    scripts = sorted(migrations.glob("*.sql"))
    if not scripts:
        raise RuntimeError("Missing migrations")
    return [(s.name, hashlib.sha256(s.read_text(encoding='utf-8').encode()).hexdigest()) for s in scripts]


def initialize(path=DB, migrations=ROOT / "migrations"):
    expected = migration_history(migrations)
    fresh = not path.exists()
    if fresh:
        path.touch(exist_ok=False)
    with closing(connect(path)) as db:
        if fresh:
            applied = []
        else:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "schema_migrations" not in tables:
                raise ValueError("Unrecognized database, refusing to modify it")
            applied = db.execute("SELECT version, checksum FROM schema_migrations ORDER BY version").fetchall()
            if not applied or applied != expected[:len(applied)]:
                raise ValueError("Incompatible migration history")
        if len(applied) == len(expected):
            return
        if not fresh:
            backup(path)
        db.execute("PRAGMA journal_mode=WAL")
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY, checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            ) STRICT""")
            # Execute statements separately to avoid executescript's implicit commit.
            for record in expected[len(applied):]:
                script = migrations / record[0]
                sql = ""
                for line in script.read_text(encoding="utf-8").splitlines(True):
                    sql += line
                    if sqlite3.complete_statement(sql):
                        db.execute(sql)
                        sql = ""
                if sql.strip():
                    raise ValueError(f"Incomplete SQL in {script.name}")
                db.execute("INSERT INTO schema_migrations(version,checksum) VALUES (?,?)", record)
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Migration produced invalid foreign keys")


if __name__ == "__main__":
    initialize()
    print(f"Ready: {DB}")
