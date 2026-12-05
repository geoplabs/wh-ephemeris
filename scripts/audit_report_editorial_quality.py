"""Run reusable editorial checks against one or more generated report PDFs.

Examples:
    python scripts/audit_report_editorial_quality.py output/report.pdf
    python scripts/audit_report_editorial_quality.py --report-type western-career a.pdf b.pdf
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.services.report_editorial_quality import audit_pdf_editorial_quality


def main() -> int:
    parser = argparse.ArgumentParser(description="Check generated report PDFs for common editorial defects.")
    parser.add_argument("pdf", nargs="+", type=Path, help="PDF file(s) to inspect")
    parser.add_argument("--report-type", default="report", help="Label shown in the audit output")
    args = parser.parse_args()

    results = []
    failed = False
    for pdf_path in args.pdf:
        try:
            result = audit_pdf_editorial_quality(pdf_path, args.report_type)
            results.append({"path": str(pdf_path), **result.to_dict()})
            failed = failed or any(finding.severity == "error" for finding in result.findings)
        except Exception as exc:
            results.append({
                "path": str(pdf_path),
                "status": "ERROR",
                "error_type": type(exc).__name__,
                "message": str(exc),
            })
            failed = True

    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
