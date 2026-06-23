"""
UE Data Converter — Design System
Unified color palette, spacing, and stylesheet.
"""

# ── Palette ────────────────────────────────────────────────────────────────────
C = {
    # Backgrounds (darkest → lightest surface)
    "bg":           "#0b0b14",
    "surface":      "#111120",
    "surface_raised":"#181828",
    "surface_input": "#0d0d1a",
    "surface_hover": "#1e1e30",

    # Borders
    "border":       "#22223a",
    "border_mid":   "#2e2e4a",
    "border_focus": "#5b5bd6",

    # Accent (interactive)
    "accent":       "#5b5bd6",
    "accent_hover": "#6d6de0",
    "accent_press": "#4848b8",
    "accent_muted": "#2a2a6a",

    # Semantic
    "success":      "#22c55e",
    "success_dim":  "#14532d",
    "warning":      "#f59e0b",
    "warning_dim":  "#451a03",
    "error":        "#ef4444",
    "error_dim":    "#450a0a",
    "info":         "#38bdf8",

    # Text
    "text":         "#dde4f0",
    "text_sub":     "#8b96b0",
    "text_muted":   "#515870",
    "text_disabled":"#363650",

    # Log
    "log_bg":       "#070710",
    "log_ts":       "#2e3a52",
    "log_info":     "#c8d3e8",
    "log_success":  "#22c55e",
    "log_warning":  "#f59e0b",
    "log_error":    "#ef4444",
    "log_system":   "#515870",

    # Progress
    "prog_track":   "#16162a",
    "prog_fill_a":  "#5b5bd6",
    "prog_fill_b":  "#818cf8",
    "prog_success": "#22c55e",
    "prog_error":   "#ef4444",
}

FONT_MONO = '"Cascadia Code", "Consolas", "Courier New", monospace'
FONT_UI   = '"Segoe UI", "Inter", "Arial", sans-serif'


def stylesheet() -> str:
    return f"""
/* ── Reset ─────────────────────────────────────────────────── */
* {{ box-sizing: border-box; outline: none; }}

QWidget {{
    background-color: {C['bg']};
    color: {C['text']};
    font-family: {FONT_UI};
    font-size: 13px;
    border: none;
}}

/* ── Window chrome ──────────────────────────────────────────── */
QMainWindow, QDialog {{
    background-color: {C['bg']};
}}

/* ── Header bar ─────────────────────────────────────────────── */
QWidget#header {{
    background-color: {C['surface']};
    border-bottom: 1px solid {C['border_mid']};
}}
QLabel#app_title {{
    font-size: 18px;
    font-weight: 700;
    color: {C['text']};
    letter-spacing: 0.5px;
    background: transparent;
}}
QLabel#app_sub {{
    font-size: 10px;
    font-weight: 500;
    color: {C['text_muted']};
    letter-spacing: 2.5px;
    background: transparent;
}}
QLabel#version_badge {{
    font-size: 10px;
    color: {C['text_muted']};
    background-color: {C['surface_raised']};
    border: 1px solid {C['border_mid']};
    border-radius: 6px;
    padding: 1px 7px;
    max-height: 18px;
}}

/* ── Left config panel ──────────────────────────────────────── */
QWidget#left_panel {{
    background-color: {C['surface']};
    border-right: 1px solid {C['border']};
}}
QScrollArea#left_scroll {{
    background-color: {C['surface']};
    border: none;
}}
QWidget#left_scroll_inner {{
    background-color: {C['surface']};
}}

/* ── Section headers ────────────────────────────────────────── */
QWidget#section_box {{
    background-color: transparent;
    border-left: 2px solid {C['accent_muted']};
    padding-left: 6px;
}}
QLabel#section_title {{
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 2px;
    color: {C['text_muted']};
    background: transparent;
}}

/* ── Field labels ───────────────────────────────────────────── */
QLabel#field_label {{
    font-size: 12px;
    color: {C['text_sub']};
    background: transparent;
}}
QLabel#converter_desc {{
    font-size: 11px;
    color: {C['text_muted']};
    font-style: italic;
    background: transparent;
}}

/* ── ComboBox ───────────────────────────────────────────────── */
QComboBox {{
    background-color: {C['surface_input']};
    border: 1px solid {C['border_mid']};
    border-radius: 6px;
    padding: 6px 32px 6px 10px;
    color: {C['text']};
    min-height: 34px;
    selection-background-color: {C['accent']};
}}
QComboBox:hover {{ border-color: {C['border_focus']}; }}
QComboBox:focus {{ border-color: {C['border_focus']}; }}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: right center;
    width: 28px;
    border-left: 1px solid {C['border_mid']};
    border-radius: 0 6px 6px 0;
}}
QComboBox::down-arrow {{
    width: 0; height: 0;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 6px solid {C['text_sub']};
    margin-right: 8px;
}}
QComboBox QAbstractItemView {{
    background-color: {C['surface_raised']};
    border: 1px solid {C['border_focus']};
    border-radius: 6px;
    outline: none;
    padding: 4px;
}}
QComboBox QAbstractItemView::item {{
    color: {C['text']};
    background-color: transparent;
    min-height: 30px;
    padding: 4px 10px;
    border-radius: 4px;
}}
QComboBox QAbstractItemView::item:hover {{
    color: {C['text']};
    background-color: {C['surface_hover']};
}}
QComboBox QAbstractItemView::item:selected {{
    color: #ffffff;
    background-color: {C['accent']};
}}

/* ── Line inputs ────────────────────────────────────────────── */
QLineEdit {{
    background-color: {C['surface_input']};
    border: 1px solid {C['border_mid']};
    border-radius: 6px;
    padding: 6px 10px;
    color: {C['text']};
    min-height: 34px;
    selection-background-color: {C['accent']};
}}
QLineEdit:hover {{ border-color: {C['border_focus']}; }}
QLineEdit:focus {{ border-color: {C['border_focus']}; }}
QLineEdit:read-only {{ color: {C['text_sub']}; }}
QLineEdit:disabled {{
    background-color: {C['surface']};
    color: {C['text_disabled']};
    border-color: {C['border']};
}}

/* ── Input path list ────────────────────────────────────────── */
QListWidget#path_list {{
    background-color: {C['surface_input']};
    border: 1px solid {C['border_mid']};
    border-radius: 6px;
    color: {C['text']};
    padding: 4px;
    outline: none;
}}
QListWidget#path_list::item {{
    padding: 5px 6px;
    border-radius: 4px;
    color: {C['text_sub']};
    font-size: 11px;
    font-family: {FONT_MONO};
}}
QListWidget#path_list::item:selected {{
    background-color: {C['accent_muted']};
    color: {C['text']};
}}
QListWidget#path_list::item:hover {{
    background-color: {C['surface_hover']};
}}

/* ── Buttons ────────────────────────────────────────────────── */
QPushButton {{
    background-color: {C['surface_raised']};
    border: 1px solid {C['border_mid']};
    border-radius: 6px;
    padding: 6px 14px;
    color: {C['text_sub']};
    min-height: 30px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: {C['surface_hover']};
    border-color: {C['border_focus']};
    color: {C['text']};
}}
QPushButton:pressed {{
    background-color: {C['accent_muted']};
}}
QPushButton:disabled {{
    background-color: {C['surface']};
    border-color: {C['border']};
    color: {C['text_disabled']};
}}

/* Small icon buttons */
QPushButton#btn_icon {{
    min-width: 30px;
    max-width: 30px;
    min-height: 30px;
    max-height: 30px;
    padding: 0;
    border-radius: 6px;
    font-size: 14px;
}}

/* Add/Remove path buttons */
QPushButton#btn_add_path {{
    background-color: {C['accent_muted']};
    border: 1px solid {C['accent']};
    color: {C['accent_hover']};
    border-radius: 5px;
    font-size: 11px;
    padding: 4px 10px;
    min-height: 26px;
}}
QPushButton#btn_add_path:hover {{
    background-color: {C['accent']};
    color: #ffffff;
}}
QPushButton#btn_remove_path {{
    background-color: transparent;
    border: 1px solid {C['border_mid']};
    color: {C['text_muted']};
    border-radius: 5px;
    font-size: 11px;
    padding: 4px 10px;
    min-height: 26px;
}}
QPushButton#btn_remove_path:hover {{
    border-color: {C['error']};
    color: {C['error']};
}}

/* Primary convert button */
QPushButton#btn_convert {{
    background-color: {C['accent']};
    border: 1px solid {C['accent']};
    border-radius: 8px;
    color: #ffffff;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.5px;
    min-height: 42px;
    padding: 0 20px;
}}
QPushButton#btn_convert:hover {{
    background-color: {C['accent_hover']};
    border-color: {C['accent_hover']};
}}
QPushButton#btn_convert:pressed {{
    background-color: {C['accent_press']};
}}
QPushButton#btn_convert:disabled {{
    background-color: {C['surface_raised']};
    border-color: {C['border_mid']};
    color: {C['text_disabled']};
}}

/* Cancel button */
QPushButton#btn_cancel {{
    background-color: transparent;
    border: 1px solid {C['border_mid']};
    border-radius: 8px;
    color: {C['text_muted']};
    font-size: 12px;
    min-height: 34px;
}}
QPushButton#btn_cancel:hover {{
    border-color: {C['error']};
    color: {C['error']};
    background-color: {C['error_dim']};
}}
QPushButton#btn_cancel:disabled {{
    color: {C['text_disabled']};
    border-color: {C['border']};
}}

/* Open folder button */
QPushButton#btn_open_out {{
    background-color: {C['success_dim']};
    border: 1px solid {C['success']};
    border-radius: 8px;
    color: {C['success']};
    font-size: 12px;
    min-height: 34px;
}}
QPushButton#btn_open_out:hover {{
    background-color: {C['success']};
    color: #ffffff;
}}

/* ── Radio + checkbox ───────────────────────────────────────── */
QRadioButton, QCheckBox {{
    color: {C['text_sub']};
    spacing: 8px;
    background: transparent;
    font-size: 12px;
    min-height: 22px;
}}
QRadioButton:hover, QCheckBox:hover {{ color: {C['text']}; }}
QRadioButton::indicator, QCheckBox::indicator {{
    width: 15px; height: 15px;
    border: 1.5px solid {C['border_mid']};
    background-color: {C['surface_input']};
}}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator {{ border-radius: 3px; }}
QRadioButton::indicator:hover, QCheckBox::indicator:hover {{
    border-color: {C['border_focus']};
}}
QRadioButton::indicator:checked {{
    background-color: {C['accent']};
    border-color: {C['accent']};
}}
QCheckBox::indicator:checked {{
    background-color: {C['accent']};
    border-color: {C['accent']};
}}

/* ── Right log panel ────────────────────────────────────────── */
QWidget#right_panel {{
    background-color: {C['log_bg']};
}}
QWidget#log_header {{
    background-color: {C['surface']};
    border-bottom: 1px solid {C['border']};
}}
QLabel#log_header_label {{
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 2px;
    color: {C['text_muted']};
    background: transparent;
}}
QPushButton#btn_clear_log {{
    background-color: {C['surface_raised']};
    border: 1px solid {C['border_mid']};
    border-radius: 4px;
    color: {C['text_muted']};
    font-size: 10px;
    min-height: 22px;
    min-width: 44px;
    padding: 0 8px;
}}
QPushButton#btn_clear_log:hover {{
    color: {C['text']};
    border-color: {C['border_focus']};
}}

QPlainTextEdit {{
    background-color: {C['log_bg']};
    color: {C['log_info']};
    border: none;
    font-family: {FONT_MONO};
    font-size: 12px;
    line-height: 1.5;
    selection-background-color: {C['accent_muted']};
    padding: 4px 8px;
}}

/* ── Status / progress bar area ─────────────────────────────── */
QWidget#status_bar {{
    background-color: {C['surface']};
    border-top: 1px solid {C['border_mid']};
}}
QLabel#status_text {{
    font-size: 12px;
    color: {C['text_sub']};
    background: transparent;
}}
QLabel#pct_label {{
    font-size: 12px;
    font-weight: 600;
    color: {C['text']};
    background: transparent;
    min-width: 48px;
}}
QProgressBar {{
    background-color: {C['prog_track']};
    border: none;
    border-radius: 4px;
    min-height: 6px;
    max-height: 6px;
    text-align: center;
}}
QProgressBar::chunk {{
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
        stop:0 {C['prog_fill_a']}, stop:1 {C['prog_fill_b']});
    border-radius: 4px;
}}
QProgressBar#prog_success::chunk {{ background-color: {C['success']}; }}
QProgressBar#prog_error::chunk   {{ background-color: {C['error']}; }}

/* ── Splitter handle ────────────────────────────────────────── */
QSplitter::handle {{
    background-color: {C['border']};
    width: 1px;
}}

/* ── Scrollbars ─────────────────────────────────────────────── */
QScrollBar:vertical {{
    background-color: {C['surface']};
    width: 8px;
    margin: 0;
    border-radius: 4px;
}}
QScrollBar::handle:vertical {{
    background-color: {C['border_mid']};
    border-radius: 4px;
    min-height: 24px;
    margin: 1px 1px;
}}
QScrollBar::handle:vertical:hover {{
    background-color: {C['text_muted']};
}}
QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {{
    height: 0;
    background: none;
    border: none;
}}
QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical {{
    background: none;
}}
QScrollBar:horizontal {{
    background-color: {C['surface']};
    height: 8px;
    margin: 0;
    border-radius: 4px;
}}
QScrollBar::handle:horizontal {{
    background-color: {C['border_mid']};
    border-radius: 4px;
    min-width: 24px;
    margin: 1px 1px;
}}
QScrollBar::handle:horizontal:hover {{
    background-color: {C['text_muted']};
}}
QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal {{
    width: 0;
    background: none;
    border: none;
}}
QScrollBar::add-page:horizontal,
QScrollBar::sub-page:horizontal {{
    background: none;
}}

/* ── Tooltip ────────────────────────────────────────────────── */
QToolTip {{
    background-color: {C['surface_raised']};
    border: 1px solid {C['border_focus']};
    color: {C['text']};
    padding: 5px 9px;
    border-radius: 5px;
    font-size: 12px;
}}

/* ── Credit label ───────────────────────────────────────────── */
QLabel#credit {{
    font-size: 10px;
    color: {C['text_disabled']};
    background: transparent;
    letter-spacing: 0.3px;
}}

/* ── Divider frame ──────────────────────────────────────────── */
QFrame#divider {{
    background-color: {C['border']};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
"""
