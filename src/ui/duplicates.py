from PyQt6.QtWidgets import QCheckBox

from src.models.batch import State
from src.tasks.duplicates import DuplicateRequest, duplicate_preview, move_duplicates
from src.ui.batch import directory
from src.ui.moves import MovesPage


class DuplicatesPage(MovesPage):
    compute = staticmethod(duplicate_preview)
    execute = staticmethod(move_duplicates)
    action = "移到待复核目录"

    def __init__(self):
        super().__init__()
        self.source = self.folder("照片目录")
        self.review = self.folder("待复核目录")
        self.recursive = QCheckBox("包含子目录")
        self.recursive.toggled.connect(self.clear)
        self.form.addRow(self.recursive)
        self.warning.setText(
            "逐字节比较，保留每组首份。其余副本可移到待复核目录，仍占用空间。"
        )

    def request(self):
        return DuplicateRequest(
            directory(self.source), directory(self.review), self.recursive.isChecked()
        )

    def describe(self, p):
        groups = {r.original for r in p.records if r.state == State.READY}
        size = sum(r.size for r in p.records if r.state == State.READY)
        return f"重复组 {len(groups)} · {size / 1e6:.2f} MB · " + super().describe(p)
