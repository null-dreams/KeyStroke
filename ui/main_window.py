"""Main application window for KeyStroke."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ui.code_editor import CodeEditor
from ui.typing_worker import TypingWorkerManager, WorkerAlreadyRunningError

_DARK_STYLESHEET = """
QMainWindow, QWidget#central_widget {
    background-color: #0d1117;
    color: #e6edf3;
    font-family: "Inter", "Ubuntu", "Noto Sans", sans-serif;
    font-size: 13px;
}

QFrame#header_panel, QFrame#control_panel {
    background-color: #161b22;
    border: 1px solid #2a313c;
    border-radius: 8px;
}

QLabel#app_title_label {
    color: #f0f6fc;
    font-size: 18px;
    font-weight: 600;
}

QLabel#app_subtitle_label {
    color: #8b949e;
    font-size: 12px;
}

QLabel#feedback_label {
    color: #8b949e;
    font-size: 12px;
    padding: 0 2px;
}

QLabel#feedback_label[level="error"] {
    color: #f85149;
}

QLabel#feedback_label[level="info"] {
    color: #d29922;
}

QLabel#status_indicator {
    background-color: #132a1c;
    color: #3fb950;
    border: 1px solid #234d31;
    border-radius: 11px;
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 600;
}

QLabel#status_indicator[state="typing"] {
    background-color: #12263f;
    color: #58a6ff;
    border-color: #1f426d;
}

QLabel#status_indicator[state="countdown"],
QLabel#status_indicator[state="paused"] {
    background-color: #2b2111;
    color: #d29922;
    border-color: #4d3817;
}

QLabel#status_indicator[state="cancelling"],
QLabel#status_indicator[state="error"] {
    background-color: #2e1618;
    color: #f85149;
    border-color: #5c2629;
}

QLabel#status_indicator[state="cancelled"] {
    background-color: #21262d;
    color: #8b949e;
    border-color: #30363d;
}

QPlainTextEdit#code_editor {
    background-color: #0b0f14;
    color: #e6edf3;
    border: 1px solid #2a313c;
    border-radius: 8px;
    selection-background-color: #1f6feb;
    selection-color: #ffffff;
    padding: 8px 10px;
}

QPlainTextEdit#code_editor:focus {
    border: 1px solid #388bfd;
}

QLabel.field_label {
    color: #8b949e;
    font-size: 12px;
    font-weight: 500;
}

QCheckBox {
    color: #c9d1d9;
    spacing: 7px;
    font-size: 12px;
}

QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #3b434f;
    background-color: #0d1117;
}

QCheckBox::indicator:checked {
    background-color: #2f81f7;
    border-color: #388bfd;
}

QComboBox, QSpinBox {
    background-color: #0d1117;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 5px 10px;
    min-height: 20px;
}

QComboBox:focus, QSpinBox:focus {
    border-color: #388bfd;
}

QComboBox::drop-down {
    border: none;
    width: 20px;
}

QComboBox QAbstractItemView {
    background-color: #161b22;
    color: #e6edf3;
    border: 1px solid #30363d;
    selection-background-color: #1f6feb;
}

QPushButton {
    background-color: #21262d;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 7px 16px;
    font-size: 13px;
    font-weight: 500;
    min-width: 82px;
}

QPushButton:hover:enabled {
    background-color: #2b313a;
    border-color: #484f58;
}

QPushButton:pressed:enabled {
    background-color: #1c2128;
}

QPushButton:disabled {
    background-color: #161b22;
    color: #484f58;
    border-color: #21262d;
}

QPushButton#start_button {
    background-color: #238636;
    color: #ffffff;
    border: 1px solid #2ea043;
    font-weight: 600;
}

QPushButton#start_button:hover:enabled {
    background-color: #2ea043;
    border-color: #3fb950;
}

QPushButton#start_button:disabled {
    background-color: #16261d;
    color: #4d7258;
    border-color: #1e3526;
}

QPushButton#cancel_button:enabled {
    background-color: #21262d;
    color: #f85149;
    border-color: #6e3633;
}

QPushButton#cancel_button:hover:enabled {
    background-color: #361c1d;
    border-color: #f85149;
}

QFrame#control_divider {
    background-color: #2a313c;
    max-height: 1px;
}
"""


@dataclass(frozen=True)
class _PendingTypingJob:
    text: str
    interval: float
    reset_auto_indent: bool
    auto_indent_delay: float
    protect_focus: bool


class MainWindow(QMainWindow):
    """Top-level KeyStroke application window integrated with TypingWorkerManager."""

    start_requested = Signal()
    pause_requested = Signal()
    resume_requested = Signal()
    cancel_requested = Signal()

    _AUTO_INDENT_DELAY = 0.05
    _SHUTDOWN_TIMEOUT_MS = 5000

    def __init__(
        self,
        worker_manager: TypingWorkerManager | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("main_window")
        self.setWindowTitle("KeyStroke")
        self.resize(1000, 700)
        self.setMinimumSize(760, 520)

        self._worker_manager = (
            worker_manager
            if worker_manager is not None
            else TypingWorkerManager(parent=self)
        )
        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(1000)
        self._is_counting_down = False
        self._remaining_countdown = 0
        self._pending_job: _PendingTypingJob | None = None

        self._build_ui()
        self._connect_signals()
        self.set_idle_state()
        self.setStyleSheet(_DARK_STYLESHEET)

    @property
    def worker_manager(self) -> TypingWorkerManager:
        """Return the TypingWorkerManager owned/used by this window."""
        return self._worker_manager

    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("central_widget")
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(16, 16, 16, 16)
        root_layout.setSpacing(12)

        root_layout.addWidget(self._build_header_panel())

        self.feedback_label = QLabel("", central)
        self.feedback_label.setObjectName("feedback_label")
        self.feedback_label.setWordWrap(True)
        self.feedback_label.hide()
        root_layout.addWidget(self.feedback_label)

        self.code_editor = CodeEditor(central)
        self.code_editor.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        root_layout.addWidget(self.code_editor, stretch=1)

        root_layout.addWidget(self._build_control_panel())

    def _build_header_panel(self) -> QFrame:
        panel = QFrame(self)
        panel.setObjectName("header_panel")

        layout = QHBoxLayout(panel)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)

        self.title_label = QLabel("KeyStroke", panel)
        self.title_label.setObjectName("app_title_label")
        self.subtitle_label = QLabel("Controlled keyboard automation", panel)
        self.subtitle_label.setObjectName("app_subtitle_label")

        title_col.addWidget(self.title_label)
        title_col.addWidget(self.subtitle_label)

        self.status_indicator = QLabel("Ready", panel)
        self.status_indicator.setObjectName("status_indicator")
        self.status_indicator.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout.addLayout(title_col)
        layout.addStretch(1)
        layout.addWidget(self.status_indicator, alignment=Qt.AlignmentFlag.AlignVCenter)
        return panel

    def _build_control_panel(self) -> QFrame:
        panel = QFrame(self)
        panel.setObjectName("control_panel")

        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(16, 12, 16, 12)
        panel_layout.setSpacing(10)

        options_row = QHBoxLayout()
        options_row.setSpacing(18)

        speed_label = QLabel("Typing speed", panel)
        speed_label.setProperty("class", "field_label")
        self.speed_combo = QComboBox(panel)
        self.speed_combo.setObjectName("typing_speed_combo")
        self.speed_combo.addItem("Fast (20 ms)", 0.02)
        self.speed_combo.addItem("Normal (40 ms)", 0.04)
        self.speed_combo.addItem("Moderate (70 ms)", 0.07)
        self.speed_combo.addItem("Slow (120 ms)", 0.12)
        self.speed_combo.setCurrentIndex(1)

        countdown_label = QLabel("Countdown", panel)
        countdown_label.setProperty("class", "field_label")
        self.countdown_spinbox = QSpinBox(panel)
        self.countdown_spinbox.setObjectName("countdown_spinbox")
        self.countdown_spinbox.setRange(0, 30)
        self.countdown_spinbox.setValue(5)
        self.countdown_spinbox.setSuffix(" s")

        self.auto_indent_checkbox = QCheckBox("Auto-indent cleanup", panel)
        self.auto_indent_checkbox.setObjectName("auto_indent_checkbox")
        self.auto_indent_checkbox.setChecked(False)
        self.auto_indent_checkbox.setToolTip(
            "Enable Sentinel-Space Cleanup on newlines for auto-indenting editors."
        )

        self.focus_protection_checkbox = QCheckBox("Focus protection", panel)
        self.focus_protection_checkbox.setObjectName("focus_protection_checkbox")
        self.focus_protection_checkbox.setChecked(True)
        self.focus_protection_checkbox.setToolTip(
            "Pause typing automatically if X11 focus leaves the target window."
        )

        options_row.addWidget(speed_label)
        options_row.addWidget(self.speed_combo)
        options_row.addWidget(countdown_label)
        options_row.addWidget(self.countdown_spinbox)
        options_row.addSpacing(6)
        options_row.addWidget(self.auto_indent_checkbox)
        options_row.addWidget(self.focus_protection_checkbox)
        options_row.addStretch(1)

        divider = QFrame(panel)
        divider.setObjectName("control_divider")
        divider.setFrameShape(QFrame.Shape.HLine)

        actions_row = QHBoxLayout()
        actions_row.setSpacing(10)

        self.start_button = QPushButton("Start", panel)
        self.start_button.setObjectName("start_button")
        self.pause_button = QPushButton("Pause", panel)
        self.pause_button.setObjectName("pause_button")
        self.resume_button = QPushButton("Resume", panel)
        self.resume_button.setObjectName("resume_button")
        self.cancel_button = QPushButton("Cancel", panel)
        self.cancel_button.setObjectName("cancel_button")

        actions_row.addStretch(1)
        actions_row.addWidget(self.start_button)
        actions_row.addWidget(self.pause_button)
        actions_row.addWidget(self.resume_button)
        actions_row.addWidget(self.cancel_button)

        panel_layout.addLayout(options_row)
        panel_layout.addWidget(divider)
        panel_layout.addLayout(actions_row)
        return panel

    def _connect_signals(self) -> None:
        self.start_button.clicked.connect(self.start_requested.emit)
        self.pause_button.clicked.connect(self.pause_requested.emit)
        self.resume_button.clicked.connect(self.resume_requested.emit)
        self.cancel_button.clicked.connect(self.cancel_requested.emit)

        self.start_requested.connect(self._on_start_requested)
        self.pause_requested.connect(self._on_pause_requested)
        self.resume_requested.connect(self._on_resume_requested)
        self.cancel_requested.connect(self._on_cancel_requested)

        self._countdown_timer.timeout.connect(self._on_countdown_tick)

        self._worker_manager.status_changed.connect(self._on_worker_status_changed)
        self._worker_manager.finished.connect(self._on_worker_finished)
        self._worker_manager.cancelled.connect(self._on_worker_cancelled)
        self._worker_manager.error.connect(self._on_worker_error)
        self._worker_manager.worker_terminated.connect(self._on_worker_terminated)

    def _set_status(self, text: str, state: str) -> None:
        self.status_indicator.setText(text)
        self.status_indicator.setProperty("state", state)
        self.status_indicator.style().unpolish(self.status_indicator)
        self.status_indicator.style().polish(self.status_indicator)

    def _show_feedback(self, message: str, level: str = "info") -> None:
        self.feedback_label.setText(message)
        self.feedback_label.setProperty("level", level)
        self.feedback_label.style().unpolish(self.feedback_label)
        self.feedback_label.style().polish(self.feedback_label)
        self.feedback_label.show()

    def _clear_feedback(self) -> None:
        self.feedback_label.clear()
        self.feedback_label.hide()

    def _apply_control_state(
        self,
        *,
        start_enabled: bool,
        pause_enabled: bool,
        resume_enabled: bool,
        cancel_enabled: bool,
        inputs_enabled: bool,
    ) -> None:
        self.start_button.setEnabled(start_enabled)
        self.pause_button.setEnabled(pause_enabled)
        self.resume_button.setEnabled(resume_enabled)
        self.cancel_button.setEnabled(cancel_enabled)
        self.speed_combo.setEnabled(inputs_enabled)
        self.countdown_spinbox.setEnabled(inputs_enabled)
        self.auto_indent_checkbox.setEnabled(inputs_enabled)
        self.focus_protection_checkbox.setEnabled(inputs_enabled)
        self.code_editor.setReadOnly(not inputs_enabled)

    def set_idle_state(self, status_text: str = "Ready", state: str = "ready") -> None:
        """Apply idle button/input states and status indicator."""
        self._apply_control_state(
            start_enabled=True,
            pause_enabled=False,
            resume_enabled=False,
            cancel_enabled=False,
            inputs_enabled=True,
        )
        self._set_status(status_text, state)

    def _set_countdown_state(self, seconds: int) -> None:
        self._apply_control_state(
            start_enabled=False,
            pause_enabled=False,
            resume_enabled=False,
            cancel_enabled=True,
            inputs_enabled=False,
        )
        self._set_status(f"Countdown ({seconds} s)", "countdown")
        self._show_feedback(
            f"Switch to your target editor window now. Typing starts in {seconds} s...",
            level="info",
        )

    def _set_typing_state(self) -> None:
        self._apply_control_state(
            start_enabled=False,
            pause_enabled=True,
            resume_enabled=False,
            cancel_enabled=True,
            inputs_enabled=False,
        )
        self._set_status("Typing", "typing")

    def _set_paused_state(self) -> None:
        self._apply_control_state(
            start_enabled=False,
            pause_enabled=False,
            resume_enabled=True,
            cancel_enabled=True,
            inputs_enabled=False,
        )
        self._set_status("Paused", "paused")

    def _set_cancelling_state(self) -> None:
        self._apply_control_state(
            start_enabled=False,
            pause_enabled=False,
            resume_enabled=False,
            cancel_enabled=False,
            inputs_enabled=False,
        )
        self._set_status("Cancelling", "cancelling")

    def _set_awaiting_termination_state(self, status_text: str, state: str) -> None:
        """Keep Start disabled until the previous worker thread has fully exited."""
        self._apply_control_state(
            start_enabled=False,
            pause_enabled=False,
            resume_enabled=False,
            cancel_enabled=False,
            inputs_enabled=False,
        )
        self._set_status(status_text, state)

    @Slot()
    def _on_start_requested(self) -> None:
        if self._is_counting_down or self._worker_manager.is_running():
            return

        text = self.code_text()
        if not text.strip():
            self._show_feedback(
                "Enter or paste source code before starting.",
                level="error",
            )
            self.set_idle_state("Ready", "ready")
            return

        self._clear_feedback()
        speed_data = self.speed_combo.currentData()
        interval = float(speed_data) if speed_data is not None else 0.04
        countdown = int(self.countdown_spinbox.value())

        self._pending_job = _PendingTypingJob(
            text=text,
            interval=interval,
            reset_auto_indent=self.auto_indent_checkbox.isChecked(),
            auto_indent_delay=self._AUTO_INDENT_DELAY,
            protect_focus=self.focus_protection_checkbox.isChecked(),
        )

        if countdown <= 0:
            self._launch_worker()
            return

        self._is_counting_down = True
        self._remaining_countdown = countdown
        self._set_countdown_state(self._remaining_countdown)
        self._countdown_timer.start()

    @Slot()
    def _on_countdown_tick(self) -> None:
        if not self._is_counting_down:
            self._countdown_timer.stop()
            return

        self._remaining_countdown -= 1
        if self._remaining_countdown > 0:
            self._set_countdown_state(self._remaining_countdown)
            return

        self._countdown_timer.stop()
        self._is_counting_down = False
        self._clear_feedback()
        self._launch_worker()

    def _launch_worker(self) -> None:
        job = self._pending_job
        self._pending_job = None
        if job is None:
            self.set_idle_state("Ready", "ready")
            return

        self._set_typing_state()
        try:
            self._worker_manager.start_typing(
                job.text,
                interval=job.interval,
                reset_auto_indent=job.reset_auto_indent,
                auto_indent_delay=job.auto_indent_delay,
                protect_focus=job.protect_focus,
            )
        except WorkerAlreadyRunningError as exc:
            self._show_feedback(str(exc), level="error")
            self._set_awaiting_termination_state("Error", "error")

    @Slot()
    def _on_pause_requested(self) -> None:
        if not self._worker_manager.is_running():
            return
        self._worker_manager.pause()
        self._set_paused_state()

    @Slot()
    def _on_resume_requested(self) -> None:
        if not self._worker_manager.is_running():
            return
        self._worker_manager.resume()
        self._set_typing_state()

    @Slot()
    def _on_cancel_requested(self) -> None:
        if self._is_counting_down:
            self._countdown_timer.stop()
            self._is_counting_down = False
            self._pending_job = None
            self._clear_feedback()
            self.set_idle_state("Cancelled", "cancelled")
            return

        if not self._worker_manager.is_running():
            return

        self._set_cancelling_state()
        self._worker_manager.cancel()

    @Slot(str)
    def _on_worker_status_changed(self, status: str) -> None:
        worker = self._worker_manager.current_worker
        if status == "Typing":
            if worker is not None and (
                worker.pause_event.is_set() or worker.cancel_event.is_set()
            ):
                return
            self._set_typing_state()
        elif status == "Paused":
            if worker is not None and worker.cancel_event.is_set():
                return
            self._set_paused_state()
        elif status == "Cancelling":
            self._set_cancelling_state()
        elif status == "Completed":
            self._set_awaiting_termination_state("Completed", "completed")
        elif status == "Cancelled":
            self._set_awaiting_termination_state("Cancelled", "cancelled")
        elif status == "Error":
            self._set_awaiting_termination_state("Error", "error")

    @Slot()
    def _on_worker_finished(self) -> None:
        self._clear_feedback()
        if self._worker_manager.is_running():
            self._set_awaiting_termination_state("Completed", "completed")
        else:
            self.set_idle_state("Completed", "completed")

    @Slot()
    def _on_worker_cancelled(self) -> None:
        self._clear_feedback()
        if self._worker_manager.is_running():
            self._set_awaiting_termination_state("Cancelled", "cancelled")
        else:
            self.set_idle_state("Cancelled", "cancelled")

    @Slot(str)
    def _on_worker_error(self, message: str) -> None:
        self._show_feedback(message, level="error")
        if self._worker_manager.is_running():
            self._set_awaiting_termination_state("Error", "error")
        else:
            self.set_idle_state("Error", "error")

    @Slot()
    def _on_worker_terminated(self) -> None:
        if self._is_counting_down or self._worker_manager.is_running():
            return
        current_text = self.status_indicator.text()
        current_state = self.status_indicator.property("state") or "ready"
        self.set_idle_state(current_text, str(current_state))

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cancel active countdown/worker and wait cleanly before closing."""
        if self._is_counting_down:
            self._countdown_timer.stop()
            self._is_counting_down = False
            self._pending_job = None

        if self._worker_manager.is_running():
            self._set_cancelling_state()
            exited = self._worker_manager.shutdown(timeout_ms=self._SHUTDOWN_TIMEOUT_MS)
            if not exited:
                self._show_feedback(
                    "Unable to close yet: background typing thread is still stopping.",
                    level="error",
                )
                event.ignore()
                return

        event.accept()

    def code_text(self) -> str:
        """Return the current editor text."""
        return self.code_editor.toPlainText()
