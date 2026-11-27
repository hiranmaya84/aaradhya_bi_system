"""Build a clean distributable v1.6 release ZIP excluding runtime data, backups, and caches."""

from __future__ import annotations

import zipfile
from pathlib import Path

INCLUDE_PATHS = [
    "app.py",
    "README.md",
    "CHANGELOG.md",
    "config.yaml",
    "requirements.txt",
    "run_windows.bat",
    "run_mac_linux.sh",
    "app_modules",
    "core",
    "exports",
    "docs",
    "tests",
    "scripts",
    "seed/MARG-EXPORT021126.zip",
]


def build_release_zip(project_root: Path | None = None, output_zip: Path | None = None) -> Path:
    """Create dist/aaradhya_bi_system_v1.6.zip and return its path."""
    root = (project_root or Path(__file__).resolve().parent.parent).resolve()
    dest = output_zip or (root / "dist" / "aaradhya_bi_system_v1.6.zip")
    dest.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in INCLUDE_PATHS:
            target = root / rel
            if not target.exists():
                continue
            if target.is_file():
                zf.write(target, arcname=f"aaradhya_bi_system_v1.6/{rel}")
            else:
                for item in sorted(target.rglob("*")):
                    if not item.is_file():
                        continue
                    if "__pycache__" in item.parts or item.suffix in (".pyc", ".pyo"):
                        continue
                    arc = f"aaradhya_bi_system_v1.6/{item.relative_to(root).as_posix()}"
                    zf.write(item, arcname=arc)

        # Include empty runtime directories so fresh installs have clean folder structure
        for empty_dir in ("data", "snapshots", "backups", "logs"):
            zf.writestr(f"aaradhya_bi_system_v1.6/{empty_dir}/.keep", "")

    return dest


if __name__ == "__main__":
    out = build_release_zip()
    print(f"Built release archive: {out} ({out.stat().st_size} bytes)")
