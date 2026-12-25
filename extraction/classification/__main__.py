"""Local classification exchange. No credentials, network calls or automatic uploads."""
import argparse
import json
from pathlib import Path
import sqlite3

from .chapters import inherit
from .exchange import export_batches, import_labels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    export = actions.add_parser("export")
    export.add_argument("--paper", help="One practice paper ID")
    export.add_argument("--size", type=int, default=25)
    load = actions.add_parser("import")
    load.add_argument("batches", type=Path, nargs="+")
    load.add_argument("--rule-estimates", action="store_true",
                      help="Record difficulty from local scoring rules in place of the default AI source")
    chapter = actions.add_parser("chapter")
    chapter.add_argument("bundle", type=Path)
    for action in (load, chapter):
        action.add_argument("--apply", action="store_true", help="Back up and commit after checks")
    args = parser.parse_args()
    try:
        if args.action == "export":
            output, report = export_batches(size=args.size, paper=args.paper)
        elif args.action == "import":
            output, report = import_labels(args.batches, apply=args.apply, rule_estimates=args.rule_estimates)
        else:
            output, report = inherit(args.bundle, apply=args.apply)
    except (sqlite3.Error, OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
        message = str(exc) if type(exc) is ValueError else type(exc).__name__
        parser.error(f"Check your local classification files and bank. {message}")
    print(output)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
