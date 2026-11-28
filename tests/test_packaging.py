"""The source distribution must carry every folder the tests and the CLI refer to.

``MANIFEST.in`` decides what goes into the sdist. The tests load the two
scripts from ``scripts/``, and the CLI's message about missing Sioux Falls
data names ``scripts/fetch_sioux_falls.py``, so that folder must be grafted
along with the tests and the docs.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_manifest_grafts_tests_docs_and_scripts():
    lines = {line.strip() for line in (ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines()}
    for folder in ("tests", "docs", "scripts"):
        assert f"graft {folder}" in lines, folder
        assert (ROOT / folder).is_dir(), folder
