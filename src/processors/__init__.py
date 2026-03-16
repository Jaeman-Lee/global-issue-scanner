"""Processor modules for the Global Issue Scanner.

Handles deduplication, categorization, and summarization of collected articles.
"""

from src.processors.deduplicator import Deduplicator
from src.processors.categorizer import Categorizer
from src.processors.summarizer import Summarizer

__all__ = [
    "Deduplicator",
    "Categorizer",
    "Summarizer",
]
