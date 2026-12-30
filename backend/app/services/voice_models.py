"""Models which tell voices apart: pinned sources, verified by SHA-256.

Standard library only: the Docker build and scripts/deploy.sh run this file as a script.
    python voice_models.py <directory>
"""

from __future__ import annotations

import hashlib
import io
import os
import sys
import tarfile
import urllib.request
from pathlib import Path

_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEGMENTATION = "pyannote-segmentation-3-0.onnx"
EMBEDDING = "wespeaker-voxceleb-resnet34-LM.onnx"

# file name: (SHA-256, source, SHA-256 of the source, member to take when it is an archive)
MODELS: dict[str, tuple[str, str, str, str | None]] = {
    SEGMENTATION: (
        "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079",
        f"{_RELEASES}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
        "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
        "sherpa-onnx-pyannote-segmentation-3-0/model.onnx",
    ),
    EMBEDDING: (
        "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b",
        # "recongition" is the real name of this release.
        f"{_RELEASES}/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx",
        "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b",
        None,
    ),
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def problem(directory: Path) -> str | None:
    """Name of the first missing or altered model, None when all are usable."""
    for name, (digest, *_rest) in MODELS.items():
        path = directory / name
        if not path.is_file() or _sha256(path.read_bytes()) != digest:
            return name
    return None


def install(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, (digest, url, source_digest, member) in MODELS.items():
        target = directory / name
        if target.is_file() and _sha256(target.read_bytes()) == digest:
            continue
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read()
        if _sha256(data) != source_digest:
            raise ValueError(f"Empreinte SHA-256 inattendue : {url}")
        if member:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:bz2") as archive:
                content = archive.extractfile(member)
                data = content.read() if content else b""
            if _sha256(data) != digest:
                raise ValueError(f"Empreinte SHA-256 inattendue : {member}")
        partial = target.with_suffix(".part")
        partial.write_bytes(data)
        os.replace(partial, target)


if __name__ == "__main__":
    try:
        install(Path(sys.argv[1]))
    except (OSError, ValueError, KeyError, tarfile.TarError) as exc:
        sys.exit(f"Modèles de voix non installés : {exc}")
