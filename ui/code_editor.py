"""Dark-themed monospaced code editor widget with line numbers."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPaintEvent, QResizeEvent, QTextFormat
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit, QWidget


class _LineNumberArea(QWidget):
    """Gutter widget displaying line numbers alongside CodeEditor."""

    def __init__(self, editor: CodeEditor) -> None:
        super().__init__(editor)
        self._editor = editor
        self.setObjectName("line_number_area")

    def sizeHint(self) -> QSize:
        return QSize(self._editor.line_number_area_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:
        self._editor.paint_line_numbers(event)


class CodeEditor(QPlainTextEdit):
    """Monospaced dark code editor with line numbers and current-line highlight."""

    _GUTTER_BG = QColor("#11161d")
    _GUTTER_BORDER = QColor("#262c36")
    _GUTTER_TEXT = QColor("#6e7681")
    _GUTTER_ACTIVE_TEXT = QColor("#c9d1d9")
    _ACTIVE_LINE_BG = QColor("#161b22")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("code_editor")
        self._line_number_area = _LineNumberArea(self)

        self._configure_editor()
        self._connect_signals()
        self._update_line_number_area_width(0)
        self._highlight_current_line()

    def _configure_editor(self) -> None:
        font = QFont("JetBrains Mono")
        font.setFamilies(
            ["JetBrains Mono", "Fira Code", "Ubuntu Mono", "DejaVu Sans Mono", "Monospace"]
        )
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setFixedPitch(True)
        font.setPointSize(11)
        self.setFont(font)

        space_width = QFontMetricsF(font).horizontalAdvance(" ")
        self.setTabStopDistance(space_width * 4)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setPlaceholderText(
            "Paste or enter source code here to type into the focused target window..."
        )

    def _connect_signals(self) -> None:
        self.blockCountChanged.connect(self._update_line_number_area_width)
        self.updateRequest.connect(self._update_line_number_area)
        self.cursorPositionChanged.connect(self._highlight_current_line)

    def line_number_area_width(self) -> int:
        """Compute gutter width based on total line count."""
        digits = max(2, len(str(max(1, self.blockCount()))))
        digit_width = self.fontMetrics().horizontalAdvance("9")
        return 18 + digit_width * digits

    def _update_line_number_area_width(self, _new_block_count: int) -> None:
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

    def _update_line_number_area(self, rect: QRect, dy: int) -> None:
        if dy:
            self._line_number_area.scroll(0, dy)
        else:
            self._line_number_area.update(
                0, rect.y(), self._line_number_area.width(), rect.height()
            )

        if rect.contains(self.viewport().rect()):
            self._update_line_number_area_width(0)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        contents = self.contentsRect()
        self._line_number_area.setGeometry(
            QRect(
                contents.left(),
                contents.top(),
                self.line_number_area_width(),
                contents.height(),
            )
        )

    def _highlight_current_line(self) -> None:
        extra_selections: list[QTextEdit.ExtraSelection] = []
        if not self.isReadOnly():
            selection = QTextEdit.ExtraSelection()
            selection.format.setBackground(self._ACTIVE_LINE_BG)
            selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            selection.cursor = self.textCursor()
            selection.cursor.clearSelection()
            extra_selections.append(selection)
        self.setExtraSelections(extra_selections)

    def paint_line_numbers(self, event: QPaintEvent) -> None:
        """Render line numbers in the left gutter."""
        painter = QPainter(self._line_number_area)
        painter.fillRect(event.rect(), self._GUTTER_BG)

        border_x = self._line_number_area.width() - 1
        painter.setPen(self._GUTTER_BORDER)
        painter.drawLine(border_x, event.rect().top(), border_x, event.rect().bottom())

        current_block_number = self.textCursor().blockNumber()
        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        line_height = self.fontMetrics().height()

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.setPen(
                    self._GUTTER_ACTIVE_TEXT
                    if block_number == current_block_number
                    else self._GUTTER_TEXT
                )
                painter.drawText(
                    0,
                    top,
                    self._line_number_area.width() - 8,
                    line_height,
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    str(block_number + 1),
                )

            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            block_number += 1
