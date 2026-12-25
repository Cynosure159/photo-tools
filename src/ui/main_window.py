from PyQt6.QtWidgets import QMainWindow, QMessageBox, QTabWidget

from src.ui.duplicates import DuplicatesPage
from src.ui.moves import RecoveryPage
from src.ui.organize import ArchivePage, RenamePage
from src.ui.raw_cleanup_page import RawCleanupPage
from src.ui.time_shift_page import TimeShiftPage


class MainWindow(QMainWindow):
    closing = False

    def __init__(self):
        super().__init__()
        self.setWindowTitle("photo-tools")
        self.resize(1280, 800)
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        for page, title in (
            (TimeShiftPage(), "照片校时"),
            (RawCleanupPage(), "原片筛选"),
            (DuplicatesPage(), "重复照片"),
            (RenamePage(), "批量重命名"),
            (ArchivePage(), "日期归档"),
            (RecoveryPage(), "批次恢复"),
        ):
            self.tabs.addTab(page, title)
            page.busyChanged.connect(self.busy)

    def busy(self, running):
        active = self.sender()
        for i in range(self.tabs.count()):
            page = self.tabs.widget(i)
            if page != active:
                self.tabs.setTabEnabled(i, not running)
                if (
                    not running
                    and active.plan
                    and active.plan.finished
                    and (not page.plan or not page.plan.finished)
                ):
                    page.clear()
        if self.closing and not running:
            self.close()

    def closeEvent(self, event):
        page = self.tabs.currentWidget()
        if page.job:
            event.ignore()
            dialog = QMessageBox(self)
            dialog.setText("任务进行中，如何关闭窗口？")
            stop = dialog.addButton(
                "完成当前文件后停止", QMessageBox.ButtonRole.DestructiveRole
            )
            wait = dialog.addButton("等待任务完成", QMessageBox.ButtonRole.AcceptRole)
            dialog.addButton(QMessageBox.StandardButton.Cancel)
            dialog.exec()
            if dialog.clickedButton() in (stop, wait):
                if page.job is None:
                    event.accept()
                    return
                self.closing = True
                if dialog.clickedButton() == stop:
                    page.cancel()
            return
        super().closeEvent(event)
