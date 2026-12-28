"""Bump VERSION (semver) and print it. Use with every worker change, in the same commit:

    python3 scripts/bump_version.py patch     # 0.3.0 -> 0.3.1  (fixes)
    python3 scripts/bump_version.py minor     # 0.3.1 -> 0.4.0  (new capability)
    git add VERSION <changed files> && git commit -m "..." && git push

Pushing main makes RunPod build the new image; the health call then reports the new version.
"""
import re
import sys
from pathlib import Path

f = Path(__file__).resolve().parents[1] / "VERSION"
major, minor, patch = (int(x) for x in f.read_text().strip().split("."))
part = sys.argv[1] if len(sys.argv) > 1 else "patch"
if part == "major":
    major, minor, patch = major + 1, 0, 0
elif part == "minor":
    minor, patch = minor + 1, 0
elif part == "patch":
    patch += 1
else:
    sys.exit("usage: bump_version.py [major|minor|patch]")
new = f"{major}.{minor}.{patch}"
assert re.fullmatch(r"\d+\.\d+\.\d+", new)
f.write_text(new + "\n")
print(new)
