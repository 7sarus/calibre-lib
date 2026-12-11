#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Reusable Qt widgets for LibGen Downloader: toast, sortable size cell,
multi-check combobox, in-window message box, and the history settings dialog.
Kept out of dialog.py so that module stays about search/queue/download flow.
"""

from qt.core import (
    Qt,
    QComboBox,
    QDialog,
    QEventLoop,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStandardItem,
    QStandardItemModel,
    QTableWidgetItem,
    QVBoxLayout,
    QCheckBox,
    QTimer,
    pyqtSignal,
)

try:
    from calibre_plugins.libgen_store.config import (
        prefs,
        clear_all_history,
        cleanup_expired_history,
    )
except ImportError:
    from config import (
        prefs,
        clear_all_history,
        cleanup_expired_history,
    )

PRIMARY_BUTTON_STYLE = "font-weight: 600; padding: 5px 14px;"


def format_bandwidth(speed_kb):
    """Format throughput given in KB/s into B/s, KB/s, or MB/s."""
    if speed_kb <= 0:
        return "0 KB/s"
    if speed_kb >= 1024:
        return f"{speed_kb / 1024.0:.2f} MB/s"
    if speed_kb >= 10:
        return f"{speed_kb:.0f} KB/s"
    if speed_kb >= 1:
        return f"{speed_kb:.1f} KB/s"
    return f"{speed_kb * 1024.0:.0f} B/s"


class ToastOverlay(QLabel):
    """Lightweight non-blocking floating toast notification."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "background-color: rgba(20, 24, 30, 230); color: #00d4aa; "
            "border: 1px solid #00d4aa; border-radius: 6px; "
            "padding: 8px 16px; font-weight: 600; font-size: 12px;"
        )
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_toast(self, text, duration_ms=2200):
        self.setText(text)
        self.adjustSize()
        if self.parent():
            p_geom = self.parent().rect()
            x = (p_geom.width() - self.width()) // 2
            y = p_geom.height() - self.height() - 48
            self.move(max(10, x), max(10, y))
        self.raise_()
        self.show()
        self._timer.start(duration_ms)


class SizeTableWidgetItem(QTableWidgetItem):
    """Table cell that sorts by real size (KB/MB/GB) instead of by text."""

    def __lt__(self, other):
        def _parse(s):
            if not s or s == "-":
                return 0.0
            s_upper = s.upper()
            try:
                val = float(''.join(c for c in s_upper if c.isdigit() or c == '.'))
                if "KB" in s_upper:
                    return val * 1024
                if "MB" in s_upper:
                    return val * 1024 * 1024
                if "GB" in s_upper:
                    return val * 1024 * 1024 * 1024
                return val
            except ValueError:
                return 0.0
        return _parse(self.text()) < _parse(other.text())


class CheckableComboBox(QComboBox):
    """Combo box with multi-select checkboxes and an 'Any' reset entry."""

    selection_changed = pyqtSignal(list)

    LANG_CODE_MAP = {
        "English": "EN",
        "Spanish": "ES",
        "French": "FR",
        "German": "DE",
        "Russian": "RU",
        "Italian": "IT",
        "Portuguese": "PT",
        "Chinese": "ZH",
        "Japanese": "JA",
        "Any": "Any",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setModel(QStandardItemModel(self))
        self.setEditable(True)
        self.lineEdit().setReadOnly(True)
        self.lineEdit().setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.view().pressed.connect(self.handle_item_pressed)

    def handle_item_pressed(self, index):
        item = self.model().itemFromIndex(index)
        if not item:
            return
        if item.text() == "Any":
            for r in range(self.model().rowCount()):
                it = self.model().item(r)
                if it:
                    it.setCheckState(Qt.CheckState.Checked if r == index.row() else Qt.CheckState.Unchecked)
        else:
            any_item = self.model().item(0)
            if any_item and any_item.text() == "Any":
                any_item.setCheckState(Qt.CheckState.Unchecked)
            new_state = Qt.CheckState.Unchecked if item.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked
            item.setCheckState(new_state)

            has_checked = any(
                self.model().item(r).checkState() == Qt.CheckState.Checked
                for r in range(self.model().rowCount())
                if self.model().item(r)
            )
            if not has_checked and any_item:
                any_item.setCheckState(Qt.CheckState.Checked)

        self.update_display_text()
        self.selection_changed.emit(self.checked_items())

    def add_checkable_items(self, items, checked_items=None):
        self.model().clear()
        checked_set = set(checked_items or ["Any"])
        if not checked_set or "Any" in checked_set:
            checked_set = {"Any"}
        for text in items:
            item = QStandardItem(text)
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            is_chk = (text in checked_set)
            item.setCheckState(Qt.CheckState.Checked if is_chk else Qt.CheckState.Unchecked)
            self.model().appendRow(item)
        self.update_display_text()

    def checked_items(self):
        checked = []
        for r in range(self.model().rowCount()):
            it = self.model().item(r)
            if it and it.checkState() == Qt.CheckState.Checked:
                checked.append(it.text())
        if not checked:
            checked = ["Any"]
        return checked

    def update_display_text(self):
        items = self.checked_items()
        if "Any" in items or not items:
            self.setEditText("Any")
            self.setToolTip("Filter by languages (Click to check multiple)")
        elif len(items) == 1:
            code = self.LANG_CODE_MAP.get(items[0], items[0][:3].upper())
            self.setEditText(code)
            self.setToolTip(f"Language: {items[0]}")
        else:
            short_codes = [self.LANG_CODE_MAP.get(i, i[:3].upper()) for i in items]
            self.setEditText(", ".join(short_codes))
            self.setToolTip(f"Languages: {', '.join(items)}")

    def hidePopup(self):
        super().hidePopup()
        self.update_display_text()


class InWindowMessageBox(QFrame):
    """Modal prompt drawn inside its parent, so the WM cannot put it behind the dialog."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("in_window_modal")
        self.setStyleSheet(
            "QFrame#in_window_modal { background: rgba(12, 12, 12, 220); }"
            "QFrame#in_window_modal_box { background: palette(window); border: 1px solid palette(mid);"
            " border-radius: 8px; }"
            "QLabel#modal_title { font-weight: 700; font-size: 13px; }"
        )
        layout = QVBoxLayout(self)
        layout.addStretch(1)
        box = QFrame(self)
        box.setObjectName("in_window_modal_box")
        box.setMaximumWidth(620)
        box_layout = QVBoxLayout(box)
        self.title_label = QLabel(box)
        self.title_label.setObjectName("modal_title")
        self.text_label = QLabel(box)
        self.text_label.setWordWrap(True)
        self.button_row = QHBoxLayout()
        box_layout.addWidget(self.title_label)
        box_layout.addWidget(self.text_label)
        box_layout.addLayout(self.button_row)
        layout.addWidget(box, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        self.hide()

    @classmethod
    def _ask(cls, parent, title, text, buttons):
        parent.completion_overlay = overlay = cls(parent)
        overlay.title_label.setText(title)
        overlay.text_label.setText(text)
        result = [None]
        loop = QEventLoop(parent)
        for label, value in buttons:
            btn = QPushButton(label, overlay)
            btn.clicked.connect(lambda _checked=False, v=value: (result.__setitem__(0, v), loop.quit()))
            overlay.button_row.addWidget(btn)
        overlay.setGeometry(parent.rect())
        overlay.raise_()
        overlay.show()
        loop.exec()
        overlay.hide()
        overlay.deleteLater()
        parent.completion_overlay = None  # stale reference breaks resizeEvent after deferred delete
        return result[0]

    @classmethod
    def information(cls, parent, title, text, *args, **kwargs):
        return cls._ask(parent, title, text, [("OK", QMessageBox.StandardButton.Ok)])

    @classmethod
    def warning(cls, parent, title, text, *args, **kwargs):
        return cls._ask(parent, title, text, [("OK", QMessageBox.StandardButton.Ok)])

    @classmethod
    def question(cls, parent, title, text, *args, **kwargs):
        return cls._ask(parent, title, text, [
            ("Yes", QMessageBox.StandardButton.Yes),
            ("No", QMessageBox.StandardButton.No),
        ])


class HistorySettingsDialog(QDialog):
    """Configuration dialog for search & download history limits and auto-retention."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("History & Retention Settings")
        self.setMinimumWidth(380)
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.save_history_checkbox = QCheckBox("Save search query history and enable autocomplete", self)
        self.save_history_checkbox.setChecked(bool(prefs.get("save_search_history", False)))
        form.addRow("Search History:", self.save_history_checkbox)

        self.max_search_spin = QSpinBox(self)
        self.max_search_spin.setRange(5, 1000)
        self.max_search_spin.setValue(int(prefs.get("max_search_history", 50)))
        form.addRow("Max Search Queries:", self.max_search_spin)

        self.max_dl_spin = QSpinBox(self)
        self.max_dl_spin.setRange(5, 1000)
        self.max_dl_spin.setValue(int(prefs.get("max_download_history", 50)))
        form.addRow("Max Download History:", self.max_dl_spin)

        self.retention_spin = QSpinBox(self)
        self.retention_spin.setRange(0, 365)
        self.retention_spin.setSuffix(" days")
        self.retention_spin.setSpecialValueText("Never (Keep indefinitely)")
        self.retention_spin.setValue(int(prefs.get("history_retention_days", 30)))
        self.retention_spin.setToolTip("Auto-clears search queries and download logs older than X days. Set to 0 to disable.")
        form.addRow("Clear History After:", self.retention_spin)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.clear_all_btn = QPushButton("Clear All History", self)
        self.clear_all_btn.clicked.connect(self.on_clear_all)
        btn_row.addWidget(self.clear_all_btn)
        btn_row.addStretch()

        self.save_btn = QPushButton("Save", self)
        self.save_btn.setStyleSheet(PRIMARY_BUTTON_STYLE)
        self.save_btn.clicked.connect(self.on_save)
        btn_row.addWidget(self.save_btn)

        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.cancel_btn)

        layout.addLayout(btn_row)

    def on_clear_all(self):
        reply = QMessageBox.question(
            self,
            "Clear History",
            "Are you sure you want to clear all search query and download history?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            clear_all_history("all")
            QMessageBox.information(self, "History Cleared", "Search and download history have been cleared.")

    def on_save(self):
        prefs["save_search_history"] = self.save_history_checkbox.isChecked()
        prefs["max_search_history"] = self.max_search_spin.value()
        prefs["max_download_history"] = self.max_dl_spin.value()
        prefs["history_retention_days"] = self.retention_spin.value()
        cleanup_expired_history()
        self.accept()
