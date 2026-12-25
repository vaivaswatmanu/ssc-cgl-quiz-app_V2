"""Import one full, locally reviewed Phase 3 extraction into the existing question bank."""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from database.init_db import DB, backup, connect, migration_history
from extraction.importers.shift_bundle import ImportRejected, load_bundle
from extraction.importers.shift_store import already_imported, insert_shift
from extraction.inspect_pdf import ROOT, SOURCES, write_json
from extraction.validate_shift import local_file


def verify_assets(bundle, directory):
    if directory.resolve() != directory.parent.resolve() / directory.name:
        raise ImportRejected("Bank asset directory is redirected")
    for asset in bundle.assets():
        try:
            path = local_file(directory, asset["file_path"].removeprefix("assets/"))
        except ValueError as exc:
            raise ImportRejected("Missing or redirected bank image") from exc
        if hashlib.sha256(path.read_bytes()).hexdigest() != asset["sha256"]:
            raise ImportRejected("Bank asset hash mismatch")


@contextmanager
def publish_assets(bundle, assets):
    """Publish before SQL commit. Undo only files created here on ordinary failure."""
    if not bundle.summary["assets"]:
        yield
        return
    assets.mkdir(exist_ok=True)
    directory = assets / f".staging-{uuid4().hex}"
    directory.mkdir()
    files, folders = [], set()
    try:
        for asset in bundle.assets():
            relative = Path(asset["file_path"].removeprefix("assets/"))
            data = local_file(bundle.root, asset["file_path"]).read_bytes()
            (directory / relative.parent).mkdir(exist_ok=True)
            folders.add(relative.parent)
            with (directory / relative).open("xb") as dest:
                files.append(relative)
                dest.write(data)
        verify_assets(bundle, directory)
        target = assets / bundle.digest
        if target.exists() or target.is_symlink():
            raise ImportRejected("Bank asset directory already exists. Inspect it before retrying.")
        directory.rename(target)
        directory = target
        yield
    except BaseException:
        for name in files:
            (directory / name).unlink(missing_ok=True)
        for folder in folders:
            (directory / folder).rmdir()
        directory.rmdir()
        raise


def expected_rows(bundle):
    return {
        "papers": 1, "source_files": 1, "paper_sections": len(bundle.validated["paper"]["sections"]),
        "questions": bundle.summary["questions"], "options": bundle.summary["options"],
        "passages": bundle.summary["passages"], "question_assets": bundle.summary["assets"],
        "answer_key_evidence": len(bundle.raw["evidence"]),
        "question_sources": bundle.summary["questions"], "validation_issues": len(bundle.issues),
    }


def import_bundle(bundle, database, assets, report, before_write=backup):
    if assets.resolve() != assets.parent.resolve() / assets.name:
        raise ImportRejected("Bank assets directory is redirected")
    with closing(connect(database, existing=True)) as db:
        db.execute("BEGIN IMMEDIATE")
        history = db.execute("SELECT version, checksum FROM schema_migrations ORDER BY version").fetchall()
        if history != migration_history():
            raise ImportRejected("Incompatible schema. Check database.init_db first.")
        if already_imported(db, bundle):
            verify_assets(bundle, assets / bundle.digest)
            db.rollback()
            return "already_imported"

        # BEGIN IMMEDIATE excludes another writer during the backup, duplicate
        # check and insert. Closing this connection rolls back any uncommitted work.
        report["backup"] = before_write(database).name
        expected = expected_rows(bundle)
        before = db.total_changes
        duplicates = insert_shift(db, bundle)
        if db.total_changes - before != sum(expected.values()):
            raise ImportRejected("Unexpected number of rows written")
        usage, completeness = db.execute(
            "SELECT usage_type, completeness_status FROM papers WHERE id=?", (bundle.paper_id,)
        ).fetchone()
        if usage != "unassigned":
            raise ImportRejected("Unexpected paper allocation")
        with publish_assets(bundle, assets):
            db.commit()
        report.update(inserted=expected, questions_with_exact_matches=duplicates,
                      usage_type=usage, completeness_status=completeness)
        return "imported"


def run(root, *, database=DB, sources=SOURCES, assets=ROOT / "assets", reports=ROOT / "data" / "imports"):
    """Save a separate report for each attempt. Never edit a Phase 3 bundle."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = reports / stamp
    output.mkdir(parents=True)
    report = {"run": stamp, "bundle": root.name, "status": "failed", "inserted": {}}
    try:
        bundle = load_bundle(root, sources)
        report.update(source_sha256=bundle.digest, paper_id=bundle.paper_id, validation=bundle.summary)
        report["status"] = import_bundle(bundle, database, assets, report)
    except ImportRejected as exc:
        report["error"] = str(exc)
    except (sqlite3.Error, OSError, ValueError, RuntimeError) as exc:
        # Do not expose data or SQL values in a report.
        report["error"] = getattr(exc, "sqlite_errorname", type(exc).__name__)
    path = output / "import_report.json"
    try:
        write_json(path, report)
    except OSError as exc:
        raise RuntimeError(f"Database result was {report['status']}. Cannot save report.") from exc
    return path, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    args = parser.parse_args()
    path, report = run(args.run_directory)
    print(path)
    print(json.dumps(report, indent=2))
    if report["status"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
