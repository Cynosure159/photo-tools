from PyQt6.QtWidgets import QComboBox, QPlainTextEdit

from src.models.batch import State
from src.models.raw_cleanup import MODES
from src.tasks.raw_cleanup import (
    build_raw_cleanup_request,
    execute_cleanup,
    generate_cleanup_preview,
)
from src.ui import dialogs
from src.ui.batch import BatchPage, directory


class RawCleanupPage(BatchPage):
    compute = staticmethod(generate_cleanup_preview)
    execute = staticmethod(execute_cleanup)

    def __init__(self):
        super().__init__()
        self.selected = self.folder("成片目录")
        self.source = self.folder("原片目录")
        self.kept = set()
        self.source.textChanged.connect(self.kept.clear)
        self.mode = QComboBox()
        for key, title in MODES.items():
            self.mode.addItem(title, key)
        self.form.addRow("清理方式", self.mode)
        self.mode.currentIndexChanged.connect(self.changed)
        self.unpaired = QPlainTextEdit()
        self.unpaired.setReadOnly(True)
        self.unpaired.setMaximumHeight(66)
        self.layout().addWidget(self.unpaired)
        self.changed()

    def changed(self):
        self.clear()
        self.warning.setText(
            "永久删除不可恢复"
            if self.mode.currentData() == "permanent"
            else "可在系统废纸篓或回收站还原，清空前仍占用空间"
        )

    def select(self, paths, enabled):
        affected = {r.path for r in self.plan.records if r.editable and r.path in paths}
        if enabled:
            self.kept.difference_update(affected)
        else:
            self.kept.update(affected)
        super().select(paths, enabled)

    def bind(self, p):
        if p and self.kept and not p.finished:
            p = p.select(self.kept, False)
        super().bind(p)
        self.unpaired.setPlainText(
            "\n".join(
                [f"未匹配成片  {x}" for x in p.missing]
                + [f"未知格式  {x}" for x in p.unknown]
            )
            if p
            else ""
        )
        self.unpaired.setVisible(bool(p and (p.missing or p.unknown)))

    def request(self):
        return build_raw_cleanup_request(
            selected_dir=directory(self.selected),
            source_dir=directory(self.source),
            delete_mode=self.mode.currentData(),
        )

    def columns(self, p):
        return [
            ("原片", lambda r: r.name),
            ("匹配成片", lambda r: ", ".join(x.name for x in r.matches)),
            ("操作 / 结果", lambda r: r.planned_action),
            ("原因", lambda r: r.message),
            ("路径", lambda r: str(r.path)),
        ]

    def describe(self, p):
        size = sum(r.size for r in p.records if r.state is State.READY)
        return (
            f"仅当前层 · 原片 {p.total} · 待核对 {p.count(State.REVIEW)}"
            f" · 原批匹配成片 {len(p.exports) - len(p.missing)}/{len(p.exports)}"
            f" · 未配 {len(p.missing)}"
            f" · 未知 {len(p.unknown)}"
            f" · 保留 {p.keep_count}"
            f" · 手动保留 {p.count(State.EXCLUDED)}"
            f" · {MODES[p.request.delete_mode]}"
            f" {p.process_count} 个文件（{size / 1e6:.2f} MB）"
        )

    def confirm(self, p):
        return dialogs.confirm_cleanup(
            self,
            f"{p.request.source_dir}\n{self.describe(p)}",
            p.request.delete_mode == "permanent",
            p.process_count,
        )
