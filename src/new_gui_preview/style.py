"""The look of the preview's own pages: neutral surfaces, thin separators, one blue accent, amber only for a warning.
It is set on those pages only, so the pages that still use the existing presentation keep their own look."""

INK, MUTED, FAINT, LINE, SURFACE, CANVAS = "#1c2430", "#5f6b7a", "#8a94a3", "#e6e8ec", "#ffffff", "#fafbfc"
ACCENT, ACCENT_SOFT, WARN, WARN_SOFT, ERROR = "#2563eb", "#eaf1ff", "#8a5a00", "#fff8e8", "#b42318"

STYLE = f"""
QWidget {{ color: {INK}; font-size: 10pt; }}
#previewBody, #previewBody QScrollArea, #previewPage {{ background: {SURFACE}; border: none; }}
#previewSidebar {{ background: {CANVAS}; border-right: 1px solid {LINE}; }}
#previewSidebar QPushButton {{ background: transparent; border: none; border-radius: 6px; padding: 7px 10px; text-align: left;
                              color: {INK}; }}
#previewSidebar QPushButton:hover {{ background: #eff1f4; }}
#previewSidebar QPushButton:checked {{ background: {ACCENT_SOFT}; color: {ACCENT}; font-weight: 600; }}
#previewSidebar QPushButton:focus {{ border: 1px solid {ACCENT}; padding: 6px 9px; }}
#brand {{ font-weight: 600; }}
#previewTag {{ color: {ACCENT}; background: {ACCENT_SOFT}; border-radius: 4px; padding: 1px 6px; font-size: 8pt; font-weight: 600; }}
#navGroup {{ color: {FAINT}; font-size: 8pt; font-weight: 600; padding: 10px 10px 2px 10px; }}
#previewHeader {{ background: {SURFACE}; border-bottom: 1px solid {LINE}; }}
#pageName {{ font-size: 13pt; font-weight: 600; }}
#previewActions {{ background: {CANVAS}; border-top: 1px solid {LINE}; }}
#groupTitle {{ font-size: 10pt; font-weight: 600; }}
#muted, #note {{ color: {MUTED}; }}
#note {{ font-size: 9pt; }}
#unit {{ color: {MUTED}; }}
#columnHead {{ color: {MUTED}; font-size: 9pt; }}
#rule {{ background: {LINE}; border: none; max-height: 1px; min-height: 1px; }}
#estimated {{ color: {ACCENT}; font-weight: 600; }}
#fixedValue {{ color: {INK}; }}
#unused {{ color: {FAINT}; }}
#warningText {{ color: {WARN}; }}
#errorText {{ color: {ERROR}; }}
QLineEdit, QComboBox {{ background: {SURFACE}; border: 1px solid #d3d8df; border-radius: 6px; padding: 4px 8px; min-height: 20px; }}
QLineEdit:hover, QComboBox:hover {{ border-color: #aab3bf; }}
QLineEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QLineEdit:disabled, QComboBox:disabled {{ background: #f3f4f6; color: {FAINT}; border-color: {LINE}; }}
QLineEdit[problem="true"], QComboBox[problem="true"] {{ border-color: #c27803; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {SURFACE}; border: 1px solid #d3d8df; selection-background-color: {ACCENT_SOFT};
                              selection-color: {INK}; }}
QPushButton {{ background: {SURFACE}; border: 1px solid #d3d8df; border-radius: 6px; padding: 5px 12px; }}
QPushButton:hover {{ background: #f5f6f8; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {FAINT}; border-color: {LINE}; background: {SURFACE}; }}
QPushButton#calculate {{ background: {ACCENT}; border-color: {ACCENT}; color: #ffffff; font-weight: 600; padding: 6px 20px; }}
QPushButton#calculate:hover {{ background: #1d4ed8; }}
QPushButton#calculate:disabled {{ background: #e6e8ec; border-color: #e6e8ec; color: {FAINT}; }}
QPushButton#link {{ border: none; background: transparent; color: {ACCENT}; padding: 2px 0; text-align: left; }}
QPushButton#link:hover {{ text-decoration: underline; }}
QPushButton#link:disabled {{ color: {FAINT}; }}
QPushButton[segment="true"] {{ border: none; border-radius: 5px; padding: 4px 11px; color: {MUTED}; background: transparent; }}
QPushButton[segment="true"]:hover {{ color: {INK}; }}
QPushButton[segment="true"]:checked {{ background: {SURFACE}; color: {ACCENT}; font-weight: 600; border: 1px solid #d3d8df; }}
QPushButton[segment="true"]:focus {{ border: 1px solid {ACCENT}; }}
QPushButton[segment="true"]:disabled {{ color: {FAINT}; }}
#segments {{ background: #eff1f4; border-radius: 7px; }}
#modeOption {{ border: 1px solid {LINE}; border-radius: 8px; background: {SURFACE}; }}
#modeOption:hover {{ border-color: #aab3bf; }}
#modeOption[chosen="true"] {{ border-color: {ACCENT}; background: {ACCENT_SOFT}; }}
QToolButton#fold {{ border: none; padding: 9px 0; font-weight: 600; text-align: left; }}
QToolButton#fold:hover, QToolButton#fold:focus {{ color: {ACCENT}; }}
QTableWidget {{ border: none; background: {SURFACE}; gridline-color: transparent; selection-background-color: {ACCENT_SOFT};
               selection-color: {INK}; }}
QTableWidget::item {{ border-bottom: 1px solid {LINE}; padding: 3px 8px; }}
QHeaderView, QHeaderView::section {{ background: {SURFACE}; border: none; color: {MUTED}; font-size: 9pt; }}
QHeaderView::section {{ border-bottom: 1px solid #cfd4db; padding: 4px 11px; }}
#verdict {{ border-left: 3px solid {ACCENT}; background: #f6f9ff; }}
#verdict[tone="warn"] {{ border-left-color: #d99a1c; background: {WARN_SOFT}; }}
#verdictTitle {{ font-size: 13pt; font-weight: 600; }}
#metric {{ font-size: 15pt; font-weight: 600; }}
QProgressBar {{ background: {LINE}; border: none; border-radius: 2px; max-height: 4px; min-height: 4px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: #d3d8df; border-radius: 3px; margin: 2px; min-height: 28px; min-width: 28px; }}
QScrollBar::handle:hover {{ background: #aab3bf; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; background: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QToolTip {{ background: {SURFACE}; color: {INK}; border: 1px solid #d3d8df; padding: 4px 6px; }}
QMenu {{ background: {SURFACE}; border: 1px solid #d3d8df; }}
QMenu::item {{ padding: 6px 18px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; color: {INK}; }}
QMenu::item:disabled {{ color: {FAINT}; }}
"""
