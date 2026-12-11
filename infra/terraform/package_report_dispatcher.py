"""Create the small Lambda deployment archive used by report_worker.tf."""

from __future__ import annotations

import zipfile
from pathlib import Path


TERRAFORM_DIR = Path(__file__).resolve().parent
REPOSITORY_ROOT = TERRAFORM_DIR.parents[1]
SOURCE = REPOSITORY_ROOT / "infra" / "lambda" / "report_dispatcher.py"
OUTPUT = TERRAFORM_DIR / ".terraform" / "report_dispatcher.zip"


def main() -> None:
    if not SOURCE.is_file():
        raise SystemExit(f"Lambda source file is missing: {SOURCE}")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(OUTPUT, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(SOURCE, arcname="report_dispatcher.py")
    print(f"Created {OUTPUT}")


if __name__ == "__main__":
    main()
