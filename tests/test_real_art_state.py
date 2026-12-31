"""Unit tests for real-library overlay state helpers."""

from __future__ import annotations

from services.source_of_truth.real_art_reconciler import _unchanged_real_art_state


class _FakeState:
    def __init__(self, *, fingerprint: str, sha: str) -> None:
        self.desired_fingerprint = fingerprint
        self.uploaded_jpeg_sha256 = sha


def test_unchanged_requires_matching_fingerprint() -> None:
    state = _FakeState(fingerprint="fp-a", sha="abc")
    assert _unchanged_real_art_state(state, fingerprint="fp-b", jpeg=b"x", fingerprint_only=False) is False


def test_unchanged_requires_matching_jpeg_when_not_fingerprint_only() -> None:
    import hashlib

    data = b"jpeg-bytes"
    sha = hashlib.sha256(data).hexdigest()
    state = _FakeState(fingerprint="fp-a", sha=sha)
    assert _unchanged_real_art_state(state, fingerprint="fp-a", jpeg=data, fingerprint_only=False) is True
    assert _unchanged_real_art_state(state, fingerprint="fp-a", jpeg=b"other", fingerprint_only=False) is False


def test_unchanged_fingerprint_only_skips_jpeg_compare() -> None:
    state = _FakeState(fingerprint="fp-a", sha="old")
    assert _unchanged_real_art_state(state, fingerprint="fp-a", jpeg=None, fingerprint_only=True) is True