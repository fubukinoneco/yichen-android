"""Bounded pure Rust scoring using the original desktop deterministic algorithm.

This has no identity handle or grants. Callers own candidate scope, epoch checks,
query budgets and lifecycle; the scorer never opens a database or reads a file.
"""
from __future__ import annotations

import ctypes
import os
from typing import Sequence

from mobile_identity import MobileIdentityError, _NativeLibrary, _PU8


MAX_SCORE_REQUEST_BYTES = 2 * 1024 * 1024
MAX_SCORE_TERMS = 64
MAX_SCORE_TERM_BYTES = 512
MAX_SCORE_CANDIDATES = 128
MAX_SCORE_CANDIDATE_BYTES = 128 * 1024


class RustSemanticScorer:
    def __init__(self, library_path: str | os.PathLike[str] | None = None) -> None:
        self._native = _NativeLibrary(library_path)
        try:
            self._call = self._native.library.yichen_xingshi_score_batch
            self._call.argtypes = [_PU8, ctypes.c_size_t,
                ctypes.POINTER(_PU8), ctypes.POINTER(ctypes.c_size_t)]
            self._call.restype = ctypes.c_int
        except AttributeError as exc:
            raise MobileIdentityError("xingshi.semantic_score.unavailable") from exc

    def score_batch(self, terms: Sequence[str], candidates: Sequence[str]) -> list[int]:
        if not isinstance(terms, (list, tuple)) or not isinstance(candidates, (list, tuple)):
            raise MobileIdentityError("xingshi.semantic_score.request_invalid")
        if len(terms) > MAX_SCORE_TERMS or len(candidates) > MAX_SCORE_CANDIDATES:
            raise MobileIdentityError("xingshi.semantic_score.request_too_broad")
        if (not terms or any(type(value) is not str for value in terms)
                or any(type(value) is not str for value in candidates)):
            raise MobileIdentityError("xingshi.semantic_score.request_invalid")
        try:
            total = 0
            for values, limit in ((terms, MAX_SCORE_TERM_BYTES), (candidates, MAX_SCORE_CANDIDATE_BYTES)):
                for value in values:
                    length = len(value.encode("utf-8"))
                    total += length
                    if length > limit or total > MAX_SCORE_REQUEST_BYTES:
                        raise MobileIdentityError("xingshi.semantic_score.request_too_broad")
            raw, buffer = self._native.input({
                "schema_version": 1, "terms": terms, "candidates": candidates,
            })
        except (UnicodeError, ValueError, OverflowError) as exc:
            raise MobileIdentityError("xingshi.semantic_score.request_invalid") from exc
        output, size = _PU8(), ctypes.c_size_t()
        try:
            if len(raw) > MAX_SCORE_REQUEST_BYTES:
                raise MobileIdentityError("xingshi.semantic_score.request_too_broad")
            code = self._call(buffer, len(raw), ctypes.byref(output), ctypes.byref(size))
            result = self._native.consume(code, output, size.value)
            if not isinstance(result, dict) or set(result) != {"schema_version", "scores_micros"}:
                raise MobileIdentityError("xingshi.semantic_score.response_invalid")
            scores = result["scores_micros"]
            if (type(result["schema_version"]) is not int or result["schema_version"] != 1
                    or not isinstance(scores, list) or len(scores) != len(candidates)
                    or any(type(score) is not int or not 0 <= score <= 1_000_000 for score in scores)):
                raise MobileIdentityError("xingshi.semantic_score.response_invalid")
            return scores
        finally:
            raw[:] = b"\0" * len(raw)
