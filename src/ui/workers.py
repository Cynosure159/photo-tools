from __future__ import annotations

from typing import Any, Callable

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot


class TaskWorker(QObject):
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, function: Callable[[], Any]) -> None:
        super().__init__()
        self.function = function

    @pyqtSlot()
    def run(self) -> None:
        try:
            self.finished.emit(self.function())
        except Exception as exc:  # pragma: no cover - exercised by Qt runtime
            self.failed.emit(str(exc))
