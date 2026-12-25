from pathlib import Path

from PyQt6.QtWidgets import QFileDialog, QLineEdit

from src.models.batch import State
from src.services.moves import execute_moves, restore_preview
from src.ui.batch import BatchPage, button, line
from src.ui.dialogs import confirm_move


class MovesPage(BatchPage):
    execute = staticmethod(execute_moves)
    action = "移动"

    def columns(self, p):
        return [
            ("文件名", lambda r: r.name),
            ("状态", lambda r: r.status),
            ("目标", lambda r: str(r.target or "")),
            ("原因", lambda r: r.message),
            ("关联 XMP", lambda r: ", ".join(p.name for p in r.sidecars)),
            ("原路径", lambda r: str(r.path)),
        ]

    def describe(self, p):
        return (
            f"共 {p.total} 项 · {self.action} {p.process_count} 项 · "
            f"跳过 {p.skipped} · 待核对 {p.count(State.REVIEW)} "
            f" · 手动保留 {p.count(State.EXCLUDED)} · 批次记录 {p.journal or p.request}"
        )

    def confirm(self, p):
        return confirm_move(self, self.describe(p))


class RecoveryPage(MovesPage):
    compute = staticmethod(restore_preview)
    action = "恢复"

    def __init__(self):
        super().__init__()
        self.journal = QLineEdit()
        self.journal.textChanged.connect(self.clear)
        self.form.addRow(
            "批次记录", line(self.journal, button("打开记录…", self.choose))
        )
        self.warning.setText("移回记录中的原位置，遇到同名文件或照片变化会跳过。")

    def choose(self):
        name, _ = QFileDialog.getOpenFileName(self, "批次记录", "", "记录 (*.jsonl)")
        if name:
            self.journal.setText(name)

    def request(self):
        if not self.journal.text():
            raise ValueError("请选择批次记录")
        return Path(self.journal.text())
