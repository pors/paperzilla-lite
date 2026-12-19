"""Networkless, single-slot PDF worker. No MCP, credentials or SQLite imports."""

import os
import re
import subprocess
import sys
import time
from pathlib import Path


def convert(path):
    # All memory-heavy imports live only for the lifetime of the subprocess.
    from markitdown import MarkItDown
    from pdfminer.pdfpage import PDFPage

    if path.stat().st_size > 24 * 1024 * 1024:
        raise ValueError("File too large")
    with path.open("rb") as file:
        for i, _ in enumerate(PDFPage.get_pages(file), start=1):
            if i > 100:
                raise ValueError("Too many pages")
    text = MarkItDown(enable_plugins=False).convert_local(str(path)).text_content.strip()
    if len(text) < 40 or len(text.encode()) > 8 * 1024 * 1024:
        raise ValueError("No usable text or output too large")
    path.with_suffix(".part").write_text(text, encoding="utf-8")


def process(path):
    if not re.fullmatch(r"[a-f0-9]{32}\.pdf", path.name) or path.is_symlink():
        return
    partial = path.with_suffix(".part")
    try:
        subprocess.run(
            [sys.executable, __file__, "extract", str(path)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=100,
        )
        partial.replace(path.with_suffix(".md"))
    except (OSError, subprocess.SubprocessError):
        path.with_suffix(".error").touch()
    finally:
        partial.unlink(missing_ok=True)
        path.unlink(missing_ok=True)


def main():
    directory = Path(os.getenv("WORK_DIR", "work"))
    while True:
        for pdf in directory.glob("*.pdf"):
            if pdf.with_suffix(".md").exists() or pdf.with_suffix(".error").exists():
                pdf.unlink(missing_ok=True)
                continue
            process(pdf)
        time.sleep(1)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "extract":
        convert(Path(sys.argv[2]))
    else:
        main()
