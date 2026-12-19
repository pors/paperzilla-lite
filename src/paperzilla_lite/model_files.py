"""Fetch the two pinned Apache-2.0 MiniLM artifacts at image build time."""

import hashlib
import os
from pathlib import Path

REPO = "sentence-transformers/all-MiniLM-L6-v2"
COMMIT = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
FILES = {
    "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
    "onnx/model_qint8_arm64.onnx": "4278337fd0ff3c68bfb6291042cad8ab363e1d9fbc43dcb499fe91c871902474",
}


def directory():
    return Path(os.getenv("LITE_MODEL_DIR", Path.home() / ".cache" / "paperzilla-lite" / COMMIT))


def verified(file, sha):
    return file.is_file() and hashlib.sha256(file.read_bytes()).hexdigest() == sha


def fetch():
    import httpx

    with httpx.Client(timeout=120, follow_redirects=True) as client:
        for name, sha in FILES.items():
            dest = directory() / name
            if verified(dest, sha):
                continue
            url = f"https://huggingface.co/{REPO}/resolve/{COMMIT}/{name}"
            data = client.get(url).raise_for_status().content
            if hashlib.sha256(data).hexdigest() != sha:
                raise RuntimeError(f"Bad model checksum for {name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(dest)


if __name__ == "__main__":
    fetch()
