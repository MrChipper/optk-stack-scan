import argparse
import json
from pathlib import Path

from .capabilities import DEFAULT_MAX_FILES, scan_project


def main():
    parser = argparse.ArgumentParser(description="Detect project stacks from file and folder names only.")
    parser.add_argument("project", nargs="?", type=Path, default=Path("."))
    parser.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    parser.add_argument("--json", action="store_true", help="Print structured results")
    args = parser.parse_args()
    try:
        report = scan_project(args.project, max_files=args.max_files)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(2, f"optk-stack-scan: {error}\n")
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Scanned {report['scanned_files']} files (names only).")
        if report["truncated"]:
            print("Scan stopped at the file limit; results are partial.")
        languages = report["languages"]
        for item in languages:
            print(f"{item['name']}: {item['files']} match(es), {item['confidence']} confidence")
        if not languages:
            print("No known language markers found.")
        for item in report["platforms"]:
            print(f"Platform marker: {item['name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

