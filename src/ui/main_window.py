"""Main application window — fully rewritten for production polish."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QMimeData, Slot
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from converters.base import ConversionOptions, ConversionResult, ProgressUpdate
from converters.registry import ConverterRegistry
from ui.worker import ConverterWorker
from ui.theme import C


# ── Log level → colour map ────────────────────────────────────────────────────

_LOG_COLOURS = {
    "info":    C["log_info"],
    "warn":    C["log_warning"],
    "error":   C["log_error"],
    "success": C["log_success"],
    "system":  C["text_muted"],
    "muted":   C["log_ts"],
}


# ── Dynamic options widget ────────────────────────────────────────────────────

class OptionsWidget(QWidget):
    """Renders converter option schema (choice / bool) dynamically."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)
        self._controls: dict[str, object] = {}
        self._schema: list[dict] = []

    def load_schema(self, schema: list[dict]) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._controls.clear()
        self._schema = schema

        for opt in schema:
            key, kind, default = opt["key"], opt["type"], opt.get("default")

            if kind == "choice":
                lbl = QLabel(opt["label"])
                lbl.setObjectName("field_label")
                self._layout.addWidget(lbl)

                grp = QButtonGroup(self)
                for idx, (clabel, cval) in enumerate(opt.get("choices", [])):
                    rb = QRadioButton(clabel)
                    grp.addButton(rb, idx)
                    if cval == default:
                        rb.setChecked(True)
                    self._layout.addWidget(rb)

                self._controls[key] = (grp, opt.get("choices", []))

            elif kind == "bool":
                cb = QCheckBox(opt["label"])
                cb.setChecked(bool(default))
                self._controls[key] = cb
                self._layout.addWidget(cb)

    def get_values(self) -> dict:
        out = {}
        for opt in self._schema:
            key, kind = opt["key"], opt["type"]
            ctrl = self._controls.get(key)
            if kind == "choice" and ctrl:
                grp, choices = ctrl
                idx = grp.checkedId()
                out[key] = choices[idx][1] if 0 <= idx < len(choices) else opt.get("default")
            elif kind == "bool" and ctrl:
                out[key] = ctrl.isChecked()
        return out


# ── Drag-and-drop aware input list ────────────────────────────────────────────

class InputPathList(QListWidget):
    """List widget that accepts dragged folders/files from Explorer."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("path_list")
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        for url in event.mimeData().urls():
            path = Path(url.toLocalFile())
            self._add_path(path)
        event.acceptProposedAction()

    def add_path(self, path: Path) -> None:
        self._add_path(path)

    def _add_path(self, path: Path) -> None:
        p = str(path)
        for i in range(self.count()):
            if self.item(i).data(Qt.UserRole) == p:
                return   # already in list
        item = QListWidgetItem(str(path))
        item.setData(Qt.UserRole, p)
        item.setToolTip(p)
        self.addItem(item)

    def get_paths(self) -> list[Path]:
        return [Path(self.item(i).data(Qt.UserRole)) for i in range(self.count())]

    def remove_selected(self) -> None:
        for item in self.selectedItems():
            self.takeItem(self.row(item))

    def clear_all(self) -> None:
        self.clear()


# ── Main window ───────────────────────────────────────────────────────────────

class MainWindow(QMainWindow):

    def __init__(self):
        super().__init__()
        self._worker: Optional[ConverterWorker] = None
        self._last_output: str = ""
        self._setup_window()
        self._build_ui()
        self._connect()
        self._on_converter_changed(self._converter_combo.currentText())
        self._log("UE Data Converter ready.", "system")
        self._log("Select a data type, add input paths, and choose an output directory.", "muted")

    # ── Window ────────────────────────────────────────────────────────────────

    def _setup_window(self):
        self.setWindowTitle("UE Data Converter")
        self.setMinimumSize(1060, 640)
        self.resize(1280, 780)

    # ── Full UI build ─────────────────────────────────────────────────────────

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        vbox = QVBoxLayout(root)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(0)
        self.setCentralWidget(root)

        vbox.addWidget(self._mk_header())

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)
        splitter.addWidget(self._mk_left())
        splitter.addWidget(self._mk_right())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([360, 920])
        vbox.addWidget(splitter, stretch=1)

        vbox.addWidget(self._mk_status_bar())

    # ── Header ────────────────────────────────────────────────────────────────

    def _mk_header(self) -> QWidget:
        hdr = QWidget()
        hdr.setObjectName("header")
        hdr.setFixedHeight(62)
        row = QHBoxLayout(hdr)
        row.setContentsMargins(20, 0, 20, 0)
        row.setSpacing(14)

        # Icon gem
        gem = QLabel("◈")
        gem.setFixedSize(38, 38)
        gem.setAlignment(Qt.AlignCenter)
        gem.setStyleSheet(
            f"background-color: {C['accent']}; border-radius: 10px; "
            f"color: #fff; font-size: 20px; font-weight: bold;"
        )

        col = QVBoxLayout()
        col.setSpacing(1)
        col.setContentsMargins(0, 0, 0, 0)
        t = QLabel("UE Data Converter")
        t.setObjectName("app_title")
        s = QLabel("GEOSPATIAL DATA PIPELINE FOR UNREAL ENGINE")
        s.setObjectName("app_sub")
        col.addWidget(t)
        col.addWidget(s)

        row.addWidget(gem)
        row.addLayout(col)
        row.addStretch()

        ver = QLabel("v1.0.4")
        ver.setObjectName("version_badge")
        row.addWidget(ver)
        return hdr

    # ── Left config panel ─────────────────────────────────────────────────────

    def _mk_left(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("left_panel")
        panel.setFixedWidth(360)

        outer = QVBoxLayout(panel)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ── Scrollable config area ─────────────────────────────
        scroll = QScrollArea()
        scroll.setObjectName("left_scroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)

        inner = QWidget()
        inner.setObjectName("left_scroll_inner")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(0)

        # DATA TYPE
        lay.addWidget(self._mk_section("DATA TYPE"))
        lay.addSpacing(8)
        self._converter_combo = QComboBox()
        self._converter_combo.addItems(ConverterRegistry.names())
        lay.addWidget(self._converter_combo)
        lay.addSpacing(6)
        self._converter_desc = QLabel()
        self._converter_desc.setObjectName("converter_desc")
        self._converter_desc.setWordWrap(True)
        lay.addWidget(self._converter_desc)

        lay.addSpacing(18)
        lay.addWidget(self._divider())
        lay.addSpacing(18)

        # INPUT PATHS
        lay.addWidget(self._mk_section("INPUT PATHS"))
        lay.addSpacing(6)

        # Instruction
        hint = QLabel("Add one or more directories or files. Drag & drop supported.")
        hint.setObjectName("field_label")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addSpacing(6)

        # List widget
        self._path_list = InputPathList()
        self._path_list.setFixedHeight(112)
        lay.addWidget(self._path_list)
        lay.addSpacing(6)

        # +/- buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_row.setContentsMargins(0, 0, 0, 0)
        self._btn_add_dir  = QPushButton("+ Add Folder")
        self._btn_add_file = QPushButton("+ Add File")
        self._btn_rm       = QPushButton("Remove Selected")
        self._btn_add_dir.setObjectName("btn_add_path")
        self._btn_add_file.setObjectName("btn_add_path")
        self._btn_rm.setObjectName("btn_remove_path")
        btn_row.addWidget(self._btn_add_dir)
        btn_row.addWidget(self._btn_add_file)
        btn_row.addWidget(self._btn_rm)
        lay.addLayout(btn_row)

        lay.addSpacing(18)
        lay.addWidget(self._divider())
        lay.addSpacing(18)

        # OUTPUT
        lay.addWidget(self._mk_section("OUTPUT DIRECTORY"))
        lay.addSpacing(8)
        out_row = QHBoxLayout()
        out_row.setSpacing(6)
        out_row.setContentsMargins(0, 0, 0, 0)
        self._out_edit = QLineEdit()
        self._out_edit.setPlaceholderText("Select output directory…")
        self._btn_out = QPushButton("Browse")
        self._btn_out.setFixedWidth(68)
        out_row.addWidget(self._out_edit)
        out_row.addWidget(self._btn_out)
        lay.addLayout(out_row)

        lay.addSpacing(18)
        lay.addWidget(self._divider())
        lay.addSpacing(18)

        # OPTIONS
        lay.addWidget(self._mk_section("OPTIONS"))
        lay.addSpacing(8)
        self._options_widget = OptionsWidget()
        lay.addWidget(self._options_widget)

        lay.addStretch()
        scroll.setWidget(inner)
        outer.addWidget(scroll, stretch=1)

        # ── Fixed bottom action area ───────────────────────────
        bottom = QWidget()
        bottom.setFixedHeight(108)
        bottom.setStyleSheet(
            f"background-color: {C['surface']}; "
            f"border-top: 1px solid {C['border']};"
        )
        blay = QVBoxLayout(bottom)
        blay.setContentsMargins(16, 12, 16, 12)
        blay.setSpacing(8)

        self._btn_convert = QPushButton("Convert")
        self._btn_convert.setObjectName("btn_convert")
        self._btn_convert.setCursor(Qt.PointingHandCursor)

        self._btn_cancel = QPushButton("Cancel")
        self._btn_cancel.setObjectName("btn_cancel")
        self._btn_cancel.setCursor(Qt.PointingHandCursor)
        self._btn_cancel.setEnabled(False)

        self._btn_open_out = QPushButton("Open Output Folder")
        self._btn_open_out.setObjectName("btn_open_out")
        self._btn_open_out.setCursor(Qt.PointingHandCursor)
        self._btn_open_out.setVisible(False)

        blay.addWidget(self._btn_convert)
        blay.addWidget(self._btn_cancel)
        blay.addWidget(self._btn_open_out)
        outer.addWidget(bottom)

        return panel

    # ── Right log panel ───────────────────────────────────────────────────────

    def _mk_right(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("right_panel")
        vbox = QVBoxLayout(panel)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(0)

        # Header row
        hdr = QWidget()
        hdr.setObjectName("log_header")
        hdr.setFixedHeight(38)
        hrow = QHBoxLayout(hdr)
        hrow.setContentsMargins(16, 0, 12, 0)
        lbl = QLabel("CONVERSION LOG")
        lbl.setObjectName("log_header_label")
        self._btn_clear = QPushButton("Clear")
        self._btn_clear.setObjectName("btn_clear_log")
        hrow.addWidget(lbl)
        hrow.addStretch()
        hrow.addWidget(self._btn_clear)
        vbox.addWidget(hdr)

        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setLineWrapMode(QPlainTextEdit.NoWrap)
        vbox.addWidget(self._log_view, stretch=1)
        return panel

    # ── Status / progress bar ─────────────────────────────────────────────────

    def _mk_status_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("status_bar")
        bar.setFixedHeight(58)
        vbox = QVBoxLayout(bar)
        vbox.setContentsMargins(16, 7, 16, 5)
        vbox.setSpacing(3)

        # Progress row
        prow = QHBoxLayout()
        prow.setSpacing(10)
        self._progress = QProgressBar()
        self._progress.setRange(0, 1000)
        self._progress.setValue(0)
        self._progress.setTextVisible(False)
        self._pct_lbl = QLabel("0%")
        self._pct_lbl.setObjectName("pct_label")
        self._pct_lbl.setFixedWidth(46)
        self._pct_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        prow.addWidget(self._progress)
        prow.addWidget(self._pct_lbl)

        # Status + credit row
        bot_row = QHBoxLayout()
        bot_row.setSpacing(0)
        self._status_lbl = QLabel("Ready")
        self._status_lbl.setObjectName("status_text")
        credit = QLabel("Made with ❤️ by Ethan")
        credit.setObjectName("credit")
        bot_row.addWidget(self._status_lbl)
        bot_row.addStretch()
        bot_row.addWidget(credit)

        vbox.addLayout(prow)
        vbox.addLayout(bot_row)
        return bar

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _mk_section(self, text: str) -> QWidget:
        box = QWidget()
        box.setObjectName("section_box")
        box.setStyleSheet(
            f"QWidget#section_box {{ background: transparent; "
            f"border-left: 2px solid {C['accent_muted']}; "
            f"padding-left: 6px; margin-left: 0px; }}"
        )
        lbl = QLabel(text)
        lbl.setObjectName("section_title")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(lbl)
        return box

    def _divider(self) -> QFrame:
        f = QFrame()
        f.setObjectName("divider")
        f.setFrameShape(QFrame.HLine)
        return f

    # ── Signals ───────────────────────────────────────────────────────────────

    def _connect(self):
        self._converter_combo.currentTextChanged.connect(self._on_converter_changed)
        self._btn_add_dir.clicked.connect(self._add_dir)
        self._btn_add_file.clicked.connect(self._add_file)
        self._btn_rm.clicked.connect(self._path_list.remove_selected)
        self._btn_out.clicked.connect(self._browse_out)
        self._btn_convert.clicked.connect(self._start)
        self._btn_cancel.clicked.connect(self._cancel)
        self._btn_clear.clicked.connect(self._log_view.clear)
        self._btn_open_out.clicked.connect(self._open_out)

    # ── Slots ─────────────────────────────────────────────────────────────────

    @Slot(str)
    def _on_converter_changed(self, name: str):
        cls = ConverterRegistry.get(name)
        if cls is None:
            return
        self._converter_desc.setText(cls().description)
        self._options_widget.load_schema(cls.get_options_schema())

    @Slot()
    def _add_dir(self):
        start = self._out_edit.text() or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "Select Input Directory", start)
        if path:
            self._path_list.add_path(Path(path))

    @Slot()
    def _add_file(self):
        start = self._out_edit.text() or str(Path.home())
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Select Input File(s)", start,
            "Data files (*.shp *.csv *.tsv *.txt *.zip *.dat *.nc);;All files (*)"
        )
        for p in paths:
            self._path_list.add_path(Path(p))

    @Slot()
    def _browse_out(self):
        start = self._out_edit.text() or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "Select Output Directory", start)
        if path:
            self._out_edit.setText(path)

    @Slot()
    def _start(self):
        if self._worker and self._worker.isRunning():
            return

        input_paths = self._path_list.get_paths()
        out_text = self._out_edit.text().strip()

        # ── Validation ─────────────────────────────────────────
        errors: list[str] = []
        if not input_paths:
            errors.append("No input paths specified — add at least one folder or file.")
        else:
            for p in input_paths:
                if not p.exists():
                    errors.append(f"Input path does not exist: {p}")

        if not out_text:
            errors.append("No output directory specified.")

        if errors:
            for e in errors:
                self._log(e, "error")
            self._set_status("Validation error — see log.", is_error=True)
            return

        out_path = Path(out_text)
        try:
            out_path.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self._log(f"Cannot create output directory: {exc}", "error")
            return

        cls = ConverterRegistry.get(self._converter_combo.currentText())
        if cls is None:
            self._log("Unknown converter selected.", "error")
            return

        opts = ConversionOptions(
            output_dir=out_path,
            extra=self._options_widget.get_values(),
        )

        # ── Start ───────────────────────────────────────────────
        n = len(input_paths)
        self._last_output = out_text
        self._log("─" * 56, "muted")
        self._log(f"Starting: {cls.name}  ({n} input path{'s' if n > 1 else ''})", "system")
        for p in input_paths:
            self._log(f"  Input  → {p}", "muted")
        self._log(f"  Output → {out_path}", "muted")
        self._log("─" * 56, "muted")

        self._set_running(True)
        self._reset_progress()
        self._set_status("Starting…")

        self._worker = ConverterWorker(cls(), input_paths, opts)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.log_line.connect(self._on_log_line)
        self._worker.start()

    @Slot()
    def _cancel(self):
        if self._worker and self._worker.isRunning():
            self._worker.request_cancel()
            self._log("Cancellation requested…", "warn")
            self._btn_cancel.setEnabled(False)

    @Slot(object)
    def _on_progress(self, update: ProgressUpdate):
        pct = max(0.0, min(1.0, update.fraction))
        self._progress.setValue(int(pct * 1000))
        self._pct_lbl.setText(f"{pct * 100:.1f}%")
        txt = update.message
        if update.detail:
            txt += f"   |   {update.detail}"
        self._status_lbl.setText(txt)

    @Slot(str, str)
    def _on_log_line(self, text: str, level: str):
        self._log(text, level)

    @Slot(object)
    def _on_finished(self, results: list):
        self._set_running(False)

        successes = [r for r in results if r.success]
        failures  = [r for r in results if not r.success]
        total     = len(results)

        self._log("─" * 56, "muted")

        if failures and not successes:
            # All failed
            self._progress.setValue(1000)
            self._progress.setObjectName("prog_error")
            self._progress.setStyleSheet(
                f"QProgressBar::chunk {{ background-color: {C['error']}; border-radius: 4px; }}"
            )
            self._pct_lbl.setText("100%")
            self._set_status(f"Failed — {failures[0].message}", is_error=True)
            for r in failures:
                self._log(f"[FAILED] {r.message}", "error")
        else:
            # At least some succeeded
            self._progress.setValue(1000)
            self._progress.setStyleSheet(
                f"QProgressBar::chunk {{ background-color: {C['success']}; border-radius: 4px; }}"
            )
            self._pct_lbl.setText("100%")

            total_rec = sum(r.records_processed for r in successes)
            total_files = sum(len(r.output_files) for r in successes)
            summary = (
                f"Done — {len(successes)}/{total} job(s) succeeded, "
                f"{total_rec:,} records, {total_files} output file(s)."
            )
            self._set_status(summary)
            for r in successes:
                self._log(f"[OK] {r.message}", "success")
                for f in r.output_files:
                    try:
                        sz = Path(f).stat().st_size
                        szs = f"{sz/1_048_576:.1f} MB" if sz > 1_048_576 else f"{sz/1024:.1f} KB"
                    except Exception:
                        szs = ""
                    self._log(f"     {f}  {szs}", "muted")
            for r in failures:
                self._log(f"[FAILED] {r.message}", "error")

            self._btn_open_out.setVisible(True)

    @Slot()
    def _open_out(self):
        if self._last_output and Path(self._last_output).exists():
            subprocess.Popen(["explorer", self._last_output])

    # ── Log output ────────────────────────────────────────────────────────────

    def _log(self, text: str, level: str = "info"):
        ts = datetime.now().strftime("%H:%M:%S")
        colour_ts  = _LOG_COLOURS["muted"]
        colour_msg = _LOG_COLOURS.get(level, _LOG_COLOURS["info"])

        cur = self._log_view.textCursor()
        cur.movePosition(QTextCursor.End)

        def _put(t: str, hex_c: str):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(hex_c))
            cur.insertText(t, fmt)

        _put(f"[{ts}] ", colour_ts)
        _put(text + "\n", colour_msg)
        self._log_view.setTextCursor(cur)
        self._log_view.ensureCursorVisible()

    # ── State helpers ─────────────────────────────────────────────────────────

    def _set_running(self, running: bool):
        self._btn_convert.setEnabled(not running)
        self._btn_cancel.setEnabled(running)
        self._btn_add_dir.setEnabled(not running)
        self._btn_add_file.setEnabled(not running)
        self._btn_rm.setEnabled(not running)
        self._btn_out.setEnabled(not running)
        self._converter_combo.setEnabled(not running)
        self._options_widget.setEnabled(not running)
        if running:
            self._btn_open_out.setVisible(False)
            # Reset bar colour
            self._progress.setStyleSheet("")

    def _reset_progress(self):
        self._progress.setValue(0)
        self._progress.setStyleSheet("")
        self._pct_lbl.setText("0%")

    def _set_status(self, msg: str, is_error: bool = False):
        self._status_lbl.setText(msg)
        colour = C["error"] if is_error else C["text_sub"]
        self._status_lbl.setStyleSheet(f"color: {colour};")

    # ── Close ─────────────────────────────────────────────────────────────────

    def closeEvent(self, event):
        if self._worker and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(4000)
        event.accept()
