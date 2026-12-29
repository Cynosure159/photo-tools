from PyQt6.QtWidgets import QCheckBox, QLabel, QLineEdit, QSpinBox

from src.tasks.organize import (
    ArchiveRequest,
    RenameRequest,
    archive_preview,
    rename_preview,
)
from src.ui.batch import directory, line
from src.ui.moves import MovesPage


class RenamePage(MovesPage):
    compute = staticmethod(rename_preview)
    action = "重命名"

    def __init__(self):
        super().__init__()
        self.source = self.folder("照片目录")
        self.prefix = QLineEdit("Photo_")
        self.prefix.textChanged.connect(self.clear)
        self.start_number = QSpinBox()
        self.start_number.setRange(0, 99999999)
        self.start_number.setValue(1)
        self.width = QSpinBox()
        self.width.setRange(1, 10)
        self.width.setValue(4)
        for w in (self.start_number, self.width):
            w.valueChanged.connect(self.clear)
        self.recursive = QCheckBox("包含子目录")
        self.recursive.toggled.connect(self.clear)
        self.form.addRow(
            "文件名前缀",
            line(
                self.prefix,
                QLabel("起始序号"),
                self.start_number,
                QLabel("最少位数"),
                self.width,
                self.recursive,
            ),
        )
        self.warning.setText(
            "按原文件名顺序编号，保留扩展名。旁车文件留在原位，可能需要重新关联。"
        )

    def request(self):
        return RenameRequest(
            directory(self.source),
            self.prefix.text(),
            self.start_number.value(),
            self.width.value(),
            self.recursive.isChecked(),
        )

    def columns(self, p):
        cols = super().columns(p)
        cols.insert(2, ("新文件名", lambda r: r.target.name))
        return cols


class ArchivePage(MovesPage):
    compute = staticmethod(archive_preview)
    action = "按拍摄日期归档"

    def __init__(self):
        super().__init__()
        self.source = self.folder("照片目录")
        self.destination = self.folder("归档目录")
        self.recursive = QCheckBox("包含子目录")
        self.recursive.toggled.connect(self.clear)
        self.form.addRow(self.recursive)
        self.warning.setText(
            "按拍摄时间移到 年/月/日 目录，缺失日期保留待核对，旁车文件留在原位。"
        )

    def describe(self, p):
        return f"归档目录 {p.request.destination} · " + super().describe(p)

    def request(self):
        return ArchiveRequest(
            directory(self.source),
            directory(self.destination),
            self.recursive.isChecked(),
        )
