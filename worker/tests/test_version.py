"""VERSION is the worker's single version source; the handler must report exactly it."""
import re
from pathlib import Path

import handler

VERSION = (Path(__file__).resolve().parents[2] / "VERSION").read_text().strip()


def test_version_is_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", VERSION)


def test_handler_reports_the_version_file():
    assert handler.WORKER_VERSION == VERSION
    out = handler.handle({"input": {"mode": "nope"}})
    assert out["worker_version"] == VERSION
