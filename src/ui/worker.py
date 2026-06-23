"""Background worker — runs one or more converter jobs sequentially."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Optional

from PySide6.QtCore import QThread, Signal

from converters.base import ConversionOptions, ConversionResult, DataConverter, ProgressUpdate


class ConverterWorker(QThread):
    """
    Drives a DataConverter across one or more input paths.

    When multiple paths are given each one is processed in order.
    Progress is scaled so the bar covers 0→1 across the full batch.
    Each path's output goes into:
      - output_dir/            (single path)
      - output_dir/<name>/     (multiple paths)

    Signals
    -------
    progress(ProgressUpdate)   – scaled across the whole batch
    finished(list[ConversionResult])
    log_line(str, str)         – (text, level)
    """

    progress = Signal(object)   # ProgressUpdate
    finished = Signal(object)   # list[ConversionResult]
    log_line = Signal(str, str) # (text, level)

    def __init__(
        self,
        converter: DataConverter,
        input_paths: list[Path],
        options: ConversionOptions,
    ):
        super().__init__()
        self._converter   = converter
        self._input_paths = input_paths
        self._options     = options
        self._cancel      = Event()

    def request_cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        all_results: list[ConversionResult] = []
        n = len(self._input_paths)

        for i, inp in enumerate(self._input_paths):
            if self._cancel.is_set():
                break

            # ── Determine output directory ──────────────────────
            if n == 1:
                out_dir = self._options.output_dir
            else:
                # Use input folder name as sub-directory
                name = inp.name.replace(" ", "_") or f"input_{i + 1}"
                out_dir = self._options.output_dir / name

            try:
                out_dir.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                from converters.base import ConversionResult
                all_results.append(ConversionResult(
                    success=False,
                    message=f"Cannot create output directory {out_dir}: {exc}",
                ))
                self.log_line.emit(f"[{i+1}/{n}] Cannot create output: {exc}", "error")
                continue

            job_options = ConversionOptions(
                output_dir=out_dir,
                extra=dict(self._options.extra),
            )

            if n > 1:
                self.log_line.emit(f"── Job {i+1}/{n}: {inp.name} ──", "system")

            # ── Progress scaling ────────────────────────────────
            base  = i / n
            scale = 1.0 / n

            def make_progress_cb(b=base, s=scale, job_n=i+1):
                def cb(update: ProgressUpdate) -> None:
                    scaled_frac = b + max(0.0, min(1.0, update.fraction)) * s
                    prefix = f"[{job_n}/{n}] " if n > 1 else ""
                    scaled = ProgressUpdate(
                        fraction    = scaled_frac,
                        message     = prefix + update.message,
                        detail      = update.detail,
                        is_warning  = update.is_warning,
                        is_error    = update.is_error,
                    )
                    self.progress.emit(scaled)
                    level = "error" if update.is_error else ("warn" if update.is_warning else "info")
                    msg = prefix + update.message
                    if update.detail:
                        msg += f"  —  {update.detail}"
                    self.log_line.emit(msg, level)
                return cb

            try:
                result = self._converter.convert(
                    inp, job_options, make_progress_cb(), self._cancel.is_set
                )
            except Exception as exc:
                import traceback
                result = ConversionResult(
                    success=False,
                    message=f"Unhandled error: {exc}",
                    errors=[traceback.format_exc()],
                )

            # Emit warnings/errors from result
            for w in result.warnings:
                self.log_line.emit(w, "warn")
            for e in result.errors:
                self.log_line.emit(e, "error")

            all_results.append(result)

        self.finished.emit(all_results)
