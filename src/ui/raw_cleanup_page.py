from PyQt6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit

from src.models.batch import State
from src.models.raw_cleanup import MODES
from src.tasks.raw_cleanup import (
    build_raw_cleanup_request,
    conversions,
    execute_cleanup,
    generate_cleanup_preview,
    key,
)
from src.ui import dialogs
from src.ui.batch import BatchPage, directory, line


class RawCleanupPage(BatchPage):
    compute = staticmethod(generate_cleanup_preview)
    execute = staticmethod(execute_cleanup)

    def __init__(self):
        super().__init__()
        self.selected = self.folder("成片目录")
        self.source = self.folder("原片目录")
        self.kept = set()
        self.source.textChanged.connect(self.kept.clear)
        self.recursive = QCheckBox("包含子目录")
        self.paired = QCheckBox("优先同相对目录配对")
        self.suffix = QLineEdit()
        self.suffix.setPlaceholderText("仅去掉成片末尾，如 -编辑")
        self.conversion = QLabel()
        self.form.addRow(
            "匹配规则", line(self.recursive, self.paired, self.suffix, self.conversion)
        )
        self.recursive.toggled.connect(self.clear)
        self.paired.toggled.connect(self.clear)
        self.suffix.textChanged.connect(self.convert)
        self.previous = ()
        for edit in (self.source, self.selected):
            edit.textChanged.connect(self.reset_sample)
        self.mode = QComboBox()
        for mode, title in MODES.items():
            self.mode.addItem(title, mode)
        self.form.addRow("清理方式", self.mode)
        self.mode.currentIndexChanged.connect(self.changed)
        self.review = self.folder("待复核目录")
        self.xmp = QCheckBox("随整组移动 XMP")
        self.xmp.toggled.connect(self.clear)
        self.form.addRow(self.xmp)
        self.unpaired = QComboBox()
        self.unpaired.setPlaceholderText("成片反查 · 选择文件查看原片及缩略图")
        self.unpaired.activated.connect(self.inspect_export)
        self.layout().addWidget(self.unpaired)
        self.changed()

    def inspect_export(self):
        path = self.unpaired.currentData()
        rows = [x for x, paths in self.plan.candidates if path in paths]
        self.table.selectionModel().clear()
        self.show_row(None)
        self.display(path, str(path) + "\n" + "\n".join(str(r) for r in rows))

    def reset_sample(self):
        self.previous = ()
        self.conversion.clear()

    def convert(self):
        self.clear()
        self.update_sample()

    def update_sample(self):
        if self.previous:
            selected, stems = self.previous
            changes = conversions(selected, stems, self.suffix.text())
            if changes:
                path, stem, _ = changes[0]
                total = sum(item[2] for item in changes)
                self.conversion.setText(f"{path.stem} → {stem} · 新增 {total}")
            else:
                self.conversion.clear()

    def changed(self):
        self.clear()
        review = self.mode.currentData() == "review"
        self.review.setEnabled(review)
        self.xmp.setEnabled(review)
        if review:
            self.warning.setText("保留目录结构，可按批次移回，仍占用磁盘空间")
            return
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
        self.unpaired.clear()
        if p:
            self.previous = (p.exports, p.source_stems)
            self.update_sample()
            missing = set(p.missing)
            for group, paths in [
                ("未匹配", p.missing),
                ("未知格式", p.unknown),
                ("匹配", [x for x in p.exports if x not in missing]),
            ]:
                for path in paths:
                    label = f"{group}  {path.relative_to(p.request.selected_dir)}"
                    if key(path) != key(path, p.request.suffix):
                        label += " → " + key(path, p.request.suffix)
                    self.unpaired.addItem(label, path)
        self.unpaired.setCurrentIndex(-1)
        self.unpaired.setVisible(bool(p))

    def request(self):
        return build_raw_cleanup_request(
            selected_dir=directory(self.selected),
            source_dir=directory(self.source),
            delete_mode=self.mode.currentData(),
            recursive=self.recursive.isChecked(),
            suffix=self.suffix.text(),
            paired=self.paired.isChecked(),
            review=directory(self.review)
            if self.mode.currentData() == "review"
            else None,
            with_xmp=self.xmp.isChecked(),
        )

    def columns(self, p):
        return [
            ("原片", lambda r: r.name),
            ("匹配成片", lambda r: ", ".join(x.name for x in r.matches)),
            ("操作 / 结果", lambda r: r.planned_action),
            ("原因", lambda r: r.message),
            ("关联 XMP", lambda r: ", ".join(x.name for x in r.sidecars)),
            ("路径", lambda r: str(r.path)),
            ("目标", lambda r: str(r.target or "")),
        ]

    def describe(self, p):
        size = sum(r.size for r in p.records if r.state is State.READY)
        return (
            f"{'包含子目录' if p.request.recursive else '仅当前层'}"
            f" · 原片 {p.source_count}"
            f" · 旁车 {p.total - p.source_count}"
            f" · 待核对 {p.count(State.REVIEW)}"
            f" · 原批匹配成片 {len(p.exports) - len(p.missing)}/{len(p.exports)}"
            f" · 未配 {len(p.missing)}"
            f" · 未知 {len(p.unknown)}"
            f" · 保留 {p.keep_count}"
            f" · 手动保留 {p.count(State.EXCLUDED)}"
            f" · {MODES[p.request.delete_mode]}"
            f" {p.process_count} 个文件（{size / 1e6:.2f} MB）"
        )

    def confirm(self, p):
        if p.journal:
            return dialogs.confirm_move(
                self, self.describe(p) + "\n" + str(p.journal.parent)
            )
        return dialogs.confirm_cleanup(
            self,
            f"{p.request.source_dir}\n{self.describe(p)}",
            p.request.delete_mode == "permanent",
            p.process_count,
        )
