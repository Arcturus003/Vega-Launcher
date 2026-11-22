"""Dropdown profile switcher opened from the profile card title."""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QListWidget, QPushButton, QVBoxLayout, QWidget

_TITLE_SPLIT = re.compile(r"\s{2,}|\s+-\s+")


def split_profile_title(name: str) -> tuple[str, str]:
    """'Pack  Subtitle' or 'Pack - Subtitle' -> ('Pack', 'Subtitle'); otherwise (name, '')."""
    parts = _TITLE_SPLIT.split((name or "").strip(), maxsplit=1)
    if len(parts) == 2 and parts[0] and parts[1]:
        return parts[0].strip(), parts[1].strip()
    return (name or "").strip(), ""


class ProfileSwitcherPopup(QFrame):
    MAX_VISIBLE_ROWS = 7

    def __init__(self, search: QLineEdit, profile_list: QListWidget, add_btn: QPushButton,
                 install_btn: QPushButton, parent: QWidget):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("ProfileSwitcher")
        self.setFixedWidth(500)
        self.search = search
        self.profile_list = profile_list

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        lay.addWidget(search)
        lay.addWidget(profile_list)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addWidget(add_btn)
        btns.addWidget(install_btn)
        lay.addLayout(btns)

        profile_list.itemClicked.connect(lambda _item=None: self.hide())

    def _fit_list_height(self):
        rows = min(max(self.profile_list.count(), 1), self.MAX_VISIBLE_ROWS)
        row_h = self.profile_list.sizeHintForRow(0) if self.profile_list.count() else 74
        self.profile_list.setFixedHeight(rows * max(row_h, 1) + 6)

    def open_below(self, anchor: QWidget) -> None:
        self.search.clear()
        self._fit_list_height()
        self.adjustSize()
        self.move(anchor.mapToGlobal(QPoint(0, anchor.height() + 4)))
        self.show()
        self.search.setFocus()
