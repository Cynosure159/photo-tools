import csv
from collections import Counter
from pathlib import Path

from PyQt6.QtCore import QSettings, Qt, QThread, QThreadPool, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from src.models.batch import LABEL, State
from src.services.batch import Progress, retry, totals
from src.ui import dialogs
from src.ui.files import DirectoryEdit, Thumbnail, locate
from src.ui.table import Records, ViewFilter


class Job(QThread):
    update = pyqtSignal(str)

    def __init__(self, fn, arg):
        super().__init__()
        self.fn, self.arg = fn, arg
        self.progress = Progress(self.update.emit)
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = self.fn(self.arg, self.progress)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


def button(title, callback):
    b = QPushButton(title)
    b.clicked.connect(lambda: callback())
    return b


def line(*widgets):
    layout = QHBoxLayout()
    for w in widgets:
        layout.addWidget(w)
    return layout


def directory(edit):
    if not edit.text().strip():
        raise ValueError("请先选择目录")
    return Path(edit.text()).expanduser().absolute()


class BatchPage(QWidget):
    busyChanged = pyqtSignal(bool)
    focus_path = None
    job = None
    plan = None
    retry_plan = staticmethod(retry)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        self.inputs = QWidget()
        self.form = QFormLayout(self.inputs)
        layout.addWidget(self.inputs)
        self.warning = QLabel()
        self.warning.setStyleSheet("color:#d04f35;font-weight:bold")
        layout.addWidget(self.warning)
        self.preview = button("生成预览", self.generate)
        self.run_button = button("执行…", self.run_plan)
        self.stop = button("停止", self.cancel)
        self.retry = button("重试预览", self.retry_failed)
        self.export = button("导出 CSV", self.save)
        layout.addLayout(
            line(self.preview, self.run_button, self.stop, self.retry, self.export)
        )
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        self.search = QLineEdit()
        self.search.setPlaceholderText("查找文件名或路径")
        self.filter = QComboBox()
        self.filter.addItem("全部状态", None)
        for state, label in LABEL.items():
            self.filter.addItem(label, state)
        self.visible_count = QLabel()
        self.bulk = [
            button("勾选可见项", lambda: self.bulk_select(True)),
            button("保留可见项", lambda: self.bulk_select(False)),
            button("保留所选", lambda: self.bulk_select(False, True)),
            button("撤回所选保留", lambda: self.bulk_select(True, True)),
        ]
        layout.addLayout(line(self.search, self.filter, self.visible_count, *self.bulk))
        self.model = Records()
        self.proxy = ViewFilter()
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setDefaultSectionSize(170)
        layout.addWidget(self.table, 1)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(95)
        self.thumbnail = QLabel()
        self.thumbnail.setFixedSize(112, 92)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.locate = button("定位文件", self.reveal)
        layout.addLayout(line(self.thumbnail, self.detail, self.locate))
        self.table.selectionModel().currentRowChanged.connect(self.show_row)
        self.search.textChanged.connect(self.refilter)
        self.filter.currentIndexChanged.connect(self.refilter)
        self.model.toggle.connect(self.select)
        self.refresh()

    def folder(self, title):
        edit = DirectoryEdit()
        edit.setPlaceholderText("拖入目录或浏览…")
        recent = QSettings("photo-tools", "directories")
        key = type(self).__name__ + "/" + title

        def choose():
            value = QFileDialog.getExistingDirectory(
                self, title, edit.text() or recent.value(key, "")
            )
            if value:
                edit.setText(value)
                recent.setValue(key, value)

        self.form.addRow(title, line(edit, button("浏览…", choose)))
        edit.textChanged.connect(self.clear)
        return edit

    def clear(self):
        self.bind(None)

    def bind(self, plan):
        self.plan = plan
        self.show_row(None)
        self.model.bind(
            plan.records if plan else (), self.columns(plan) if plan else []
        )
        self.refresh()

    def refresh(self):
        p = self.plan
        busy = self.job is not None
        self.model.locked = busy or bool(p and p.finished)
        self.inputs.setDisabled(busy)
        self.preview.setDisabled(busy)
        self.run_button.setEnabled(
            bool(p and not self.model.locked and p.process_count)
        )
        self.stop.setEnabled(busy)
        self.export.setEnabled(bool(p and not busy))
        self.retry.setEnabled(
            bool(p and p.finished and not busy and any(r.retryable for r in p.records))
        )
        for b in self.bulk:
            b.setEnabled(bool(p and not self.model.locked))
        self.visible_count.setText(f"可见 {self.proxy.rowCount()}")
        summary = ""
        if p:
            summary = (
                totals(Counter(r.state for r in p.records))
                if p.finished
                else self.describe(p)
            )
            summary += "  " + p.notice
        self.summary.setText(summary)

    def show_row(self, index):
        self.pool.clear()
        self.thumbnail.clear()
        self.focus_path = None
        self.locate.setEnabled(False)
        self.detail.clear()
        if index is None or not index.isValid():
            return
        row = self.proxy.record(index)
        path = (
            row.target
            if row.target and (row.state == State.OK or getattr(row, "copied", False))
            else row.path
        )
        self.display(path, row.details())

    def display(self, path, text):
        self.focus_path = path
        self.locate.setEnabled(True)
        self.detail.setPlainText(text)
        task = Thumbnail(path)
        task.loaded.ready.connect(self.loaded)
        self.pool.start(task)

    def loaded(self, path, image, text):
        if self.focus_path == path:
            self.thumbnail.setPixmap(QPixmap.fromImage(image))
            self.detail.appendPlainText(text)
            self.detail.verticalScrollBar().setValue(0)

    def reveal(self):
        if self.focus_path:
            locate(self.focus_path)

    def refilter(self):
        self.proxy.query = self.search.text().casefold()
        self.proxy.state = self.filter.currentData()
        self.proxy.invalidateFilter()
        self.visible_count.setText(f"可见 {self.proxy.rowCount()}")

    def bulk_select(self, enabled, selected=False):
        indices = (
            self.table.selectionModel().selectedRows()
            if selected
            else (self.proxy.index(i, 0) for i in range(self.proxy.rowCount()))
        )
        self.select({self.proxy.record(idx).path for idx in indices}, enabled)

    def select(self, paths, enabled):
        if not self.model.locked and self.plan:
            self.bind(self.plan.select(paths, enabled))

    def generate(self):
        if self.job:
            return
        self.clear()
        try:
            request = self.request()
        except ValueError as exc:
            self.summary.setText(str(exc))
            return
        self.start(self.compute, request)

    def run_plan(self):
        plan = self.plan
        if (
            not self.job
            and plan
            and not plan.finished
            and plan.process_count
            and self.confirm(plan)
        ):
            self.start(self.execute, plan)

    def start(self, fn, arg):
        self.job = Job(fn, arg)
        self.job.update.connect(self.summary.setText)
        self.job.finished.connect(self.complete)
        self.busyChanged.emit(True)
        self.refresh()
        self.summary.setText("正在处理…")
        self.job.start()

    @pyqtSlot()
    def complete(self):
        job, self.job = self.job, None
        job.wait()
        job.deleteLater()
        if job.progress.stop.is_set() and job.result and not job.result.finished:
            job.result = None
            job.error = "已停止预览"
        self.bind(job.result)
        if job.error:
            self.summary.setText(job.error)
        self.busyChanged.emit(False)

    def cancel(self):
        if self.job:
            self.job.progress.stop.set()
            self.stop.setEnabled(False)
            self.summary.setText("正在停止…")

    def retry_failed(self):
        self.bind(self.retry_plan(self.plan))

    def save(self):
        name, _ = QFileDialog.getSaveFileName(
            self, "导出结果", "photos.csv", "CSV (*.csv)"
        )
        if not name:
            return
        try:
            with open(name, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow([c[0] for c in self.model.columns] + ["详情"])
                for row in self.plan.records:
                    writer.writerow(
                        [fn(row) for _, fn in self.model.columns] + [row.details()]
                    )
        except OSError as exc:
            dialogs.show_warning(self, "导出失败", str(exc))
