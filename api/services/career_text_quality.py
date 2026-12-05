"""Backward-compatible imports for the shared report editorial safeguards."""

from .report_editorial_quality import (
    collapse_adjacent_duplicate_phrases,
    find_adjacent_duplicate_phrase,
)

__all__ = ["collapse_adjacent_duplicate_phrases", "find_adjacent_duplicate_phrase"]
