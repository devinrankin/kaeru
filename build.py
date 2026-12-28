"""Package the add-on as kaeru.ankiaddon."""

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "kaeru"
OUTPUT = ROOT / "kaeru.ankiaddon"


def included(path: Path) -> bool:
    relative = path.relative_to(SOURCE)
    if not path.is_file() or path.name in ("meta.json", ".DS_Store"):
        return False
    if "__pycache__" in relative.parts:
        return False
    # Imported dictionaries live in user_files and don't belong in the package
    return relative.parts[0] != "user_files" or path.name == "README.txt"


with zipfile.ZipFile(OUTPUT, "w", zipfile.ZIP_DEFLATED) as archive:
    for path in sorted(SOURCE.rglob("*")):
        if included(path):
            archive.write(path, path.relative_to(SOURCE).as_posix())

print(f"Wrote {OUTPUT}")
