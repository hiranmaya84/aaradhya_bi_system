"""Build a clean distributable release ZIP excluding runtime data, backups, and caches."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

_SCRIPT_ROOT = Path(__file__).resolve().parent.parent
if str(_SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_ROOT))

from core.config import RELEASE_ROOT_NAME

INCLUDE_PATHS = [
    ".streamlit",
    "app.py",
    "asgi_app.py",
    "README.md",
    "CHANGELOG.md",
    "RELEASE_NOTES_v1.9.0.md",
    "RELEASE_NOTES_v2.0.0.md",
    "RELEASE_NOTES_v2.1.0.md",
    "RELEASE_NOTES_v2.2.0.md",
    "RELEASE_NOTES_v2.3.0.md",
    "RELEASE_NOTES_v2.5.0.md",
    "RELEASE_NOTES_v3.0.0.md",
    "config.yaml",
    "requirements.txt",
    "run_windows.bat",
    "run_mac_linux.sh",
    "app_modules",
    "core",
    "exports",
    "mobile_android",
    "mobile_pwa",
    "docs",
    "tests",
    "scripts",
    "seed/MARG-EXPORT021126.zip",
]


def build_release_zip(project_root: Path | None = None, output_zip: Path | None = None) -> Path:
    """Create dist/aaradhya_bi_system_v3.0.0.zip and return its path."""
    root = (project_root or Path(__file__).resolve().parent.parent).resolve()
    dest = output_zip or (root / "dist" / f"{RELEASE_ROOT_NAME}.zip")
    dest.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in INCLUDE_PATHS:
            target = root / rel
            if not target.exists():
                continue
            if target.is_file():
                zf.write(target, arcname=f"{RELEASE_ROOT_NAME}/{rel}")
            else:
                for item in sorted(target.rglob("*")):
                    if not item.is_file():
                        continue
                    if (
                        "__pycache__" in item.parts
                        or ".gradle" in item.parts
                        or ".kotlin" in item.parts
                        or "build" in item.parts
                        or item.name == "local.properties"
                        or item.suffix in (".pyc", ".pyo", ".jks", ".keystore")
                    ):
                        continue
                    arc = f"{RELEASE_ROOT_NAME}/{item.relative_to(root).as_posix()}"
                    zf.write(item, arcname=arc)

        for empty_dir in ("data", "snapshots", "backups", "logs"):
            zf.writestr(f"{RELEASE_ROOT_NAME}/{empty_dir}/.keep", "")

    return dest


if __name__ == "__main__":
    out = build_release_zip()
    print(f"Built release archive: {out} ({out.stat().st_size} bytes)")
