"""Separate process which tells the voices of an audio file apart.

    python voice_worker.py <16 kHz mono wav> <segmentation model> <embedding model> <clusters>

Writes JSON lines: {"progress": percent}, then {"turns": [[start, end, voice]]}. It is a
process of its own because sherpa-onnx cannot be interrupted: cancelling is killing it.
Voice prints only ever exist in its memory.
"""

from __future__ import annotations

import json
import os
import sys
import wave

import numpy as np
import sherpa_onnx


def emit(payload: dict[str, object]) -> None:
    try:
        print(json.dumps(payload), flush=True)
    except OSError:  # the application is gone
        os._exit(1)


def main(audio: str, segmentation: str, embedding: str, clusters: int) -> None:
    os.nice(10)  # the application stays responsive
    threads = max(1, min(8, (os.cpu_count() or 2) // 2))
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=segmentation),
            num_threads=threads,
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=embedding, num_threads=threads
        ),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=clusters),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    with wave.open(audio) as file:
        samples = np.frombuffer(file.readframes(file.getnframes()), np.int16)
    last = -1

    def progress(done: int, total: int) -> int:
        nonlocal last
        percent = min(99, done * 100 // max(total, 1))
        if percent > last:
            last = percent
            emit({"progress": percent})
        return 0

    result = sherpa_onnx.OfflineSpeakerDiarization(config).process(
        samples.astype(np.float32) / 32768, callback=progress
    )
    voices: dict[int, int] = {}  # numbered by first appearance
    emit(
        {
            "turns": [
                [round(turn.start, 2), round(turn.end, 2), voices.setdefault(turn.speaker, len(voices) + 1)]
                for turn in result.sort_by_start_time()
            ]
        }
    )


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]))
