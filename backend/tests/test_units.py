from __future__ import annotations

import pytest

from app.errors import YouTubeError
from app.services.engines import SegmentResult
from app.services.media import build_srt, format_srt_timestamp
from app.services.youtube import extract_youtube_id, sanitise_title


@pytest.mark.parametrize(
    ("url", "expected_id"),
    [
        ("https://www.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw"),
        ("https://youtube.com/watch?v=jNQXAC9IVRw&t=12", "jNQXAC9IVRw"),
        ("https://m.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw"),
        ("https://youtu.be/jNQXAC9IVRw?si=abc", "jNQXAC9IVRw"),
        ("https://www.youtube.com/shorts/jNQXAC9IVRw", "jNQXAC9IVRw"),
        ("https://www.youtube.com/embed/jNQXAC9IVRw", "jNQXAC9IVRw"),
        ("https://www.youtube.com/live/jNQXAC9IVRw", "jNQXAC9IVRw"),
    ],
)
def test_extract_youtube_id(url: str, expected_id: str) -> None:
    video_id, canonical = extract_youtube_id(url)
    assert video_id == expected_id
    assert canonical == f"https://www.youtube.com/watch?v={expected_id}"


@pytest.mark.parametrize(
    "url",
    [
        "https://vimeo.com/12345",
        "https://youtube.com.evil.example/watch?v=jNQXAC9IVRw",
        "https://user:pass@youtube.com/watch?v=jNQXAC9IVRw",
        "https://youtube.com:8443/watch?v=jNQXAC9IVRw",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://youtu.be/",
    ],
)
def test_reject_untrusted_youtube_urls(url: str) -> None:
    with pytest.raises(YouTubeError):
        extract_youtube_id(url)


def test_sanitise_title_removes_control_characters() -> None:
    assert sanitise_title("  Une\x00r\u00e9union\n importante  ") == "Une réunion importante"
    assert sanitise_title("", "Fallback") == "Fallback"


def test_srt_generation() -> None:
    assert format_srt_timestamp(0) == "00:00:00,000"
    assert format_srt_timestamp(3661.234) == "01:01:01,234"
    srt = build_srt(
        [
            SegmentResult(start=0.0, end=1.5, text="Bonjour"),
            SegmentResult(start=1.5, end=3.0, text="Au revoir"),
        ]
    )
    assert srt == (
        "1\n"
        "00:00:00,000 --> 00:00:01,500\n"
        "Bonjour\n\n"
        "2\n"
        "00:00:01,500 --> 00:00:03,000\n"
        "Au revoir\n"
    )


def test_empty_optional_paths_are_none() -> None:
    from app.config import Settings

    settings = Settings(
        _env_file=None,
        media_dir="",
        hf_home="",
        frontend_dist="",
        youtube_cookies_file="",
        database_url="",
    )
    assert settings.media_dir == settings.data_dir / "media"
    assert settings.hf_home is None
    assert settings.frontend_dist is None
    assert settings.youtube_cookies_file is None
    assert settings.database_url is not None
