import os

import pytest
from PyQt6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def settle(page):
    from PyQt6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    page.busyChanged.connect(loop.quit)
    QTimer.singleShot(5000, loop.quit)
    if page.job:
        loop.exec()
    assert page.job is None
