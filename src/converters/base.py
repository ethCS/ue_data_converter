"""Abstract base classes for data converters."""

from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional


@dataclass
class ConversionOptions:
    """User-configurable options passed to every converter."""
    output_dir: Path = Path(".")
    extra: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        return self.extra.get(key, default)


@dataclass
class ProgressUpdate:
    """Emitted by converters to report progress to the UI."""
    fraction: float          # 0.0 – 1.0, actual progress (never fake)
    message: str             # Human-readable status line
    detail: str = ""         # Optional secondary line (e.g. "12,847 / 30,390")
    is_warning: bool = False
    is_error: bool = False


@dataclass
class ConversionResult:
    success: bool
    message: str
    output_files: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    records_processed: int = 0


class DataConverter(ABC):
    """
    Abstract base class for all data converters.

    Subclass this and register with ConverterRegistry to add support for
    new data types (wind, smoke, etc.).
    """

    # ── Identity ──────────────────────────────────────────────────────────
    name: str = "Unnamed Converter"
    description: str = ""
    version: str = "1.0.0"

    # ── Supported input file extensions / patterns ────────────────────────
    supported_extensions: list[str] = []   # e.g. [".shp", ".zip"]

    @classmethod
    @abstractmethod
    def can_handle(cls, input_path: Path) -> bool:
        """
        Return True if this converter can handle the given input path.
        Called before the user starts conversion so the UI can validate early.
        """

    @classmethod
    @abstractmethod
    def get_options_schema(cls) -> list[dict]:
        """
        Return a list of option descriptors for the UI to render dynamically.

        Each descriptor is a dict with at minimum:
            {
                "key":     str,        # options.extra key
                "label":   str,        # UI label
                "type":    str,        # "choice" | "bool" | "int" | "float" | "path"
                "default": Any,
                # for "choice":
                "choices": [(label, value), ...]
            }
        """

    @abstractmethod
    def convert(
        self,
        input_path: Path,
        options: ConversionOptions,
        progress_cb: Callable[[ProgressUpdate], None],
        cancelled: Callable[[], bool],
    ) -> ConversionResult:
        """
        Execute the full conversion pipeline.

        - Call progress_cb periodically with real ProgressUpdate values.
        - Poll cancelled() regularly; if True, stop cleanly and return early.
        - Never block the thread longer than ~0.5 s between progress_cb calls.
        - Never use fake/estimated progress fractions; base them on actual work done.
        """
