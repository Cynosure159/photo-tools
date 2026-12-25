from functools import partial
from pathlib import Path

from PyQt6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QLabel, QSpinBox

from src.infrastructure.photo_time import (
    SUPPORTED_PHOTO_EXTENSIONS,
    supports_created_time_write,
)
from src.models.time_shift import NAMES
from src.tasks.time_shift import (
    build_time_shift_request,
    execute_time_shift,
    generate_preview,
    retry_time,
)
from src.ui import dialogs
from src.ui.batch import BatchPage, button, directory, line


class TimeShiftPage(BatchPage):
    cache = None

    @property
    def compute(self):
        return partial(generate_preview, cache=self.cache)

    def clear(self):
        self.cache = None
        super().clear()

    def generate(self):
        if self.job:
            return
        cached = self.cache
        super().clear()
        self.cache = cached
        try:
            request = self.request()
        except ValueError as exc:
            self.summary.setText(str(exc))
            return
        self.start(self.compute, request)

    def bind(self, plan):
        super().bind(plan)
        if plan and not plan.finished:
            self.cache = {r.path: r for r in plan.records}
        elif plan:
            self.cache = None

    def offset_changed(self):
        super().clear()

    def refresh_input(self):
        self.cache = None
        self.generate()

    execute = staticmethod(execute_time_shift)
    retry_plan = staticmethod(retry_time)

    def __init__(self):
        super().__init__()
        self.paths = ()
        self.source = self.folder("照片目录")
        self.source.textChanged.connect(lambda: self.set_files(()))
        self.file_count = QLabel("使用目录")
        self.form.addRow(
            "或指定文件",
            line(
                button("选择照片…", self.choose_files),
                self.file_count,
                button("使用目录", lambda: self.set_files(())),
                button("重新读盘", self.refresh_input),
            ),
        )
        self.direction = QComboBox()
        self.direction.addItems(["推迟", "提前"])
        self.direction.currentIndexChanged.connect(self.offset_changed)
        self.amounts = []
        for unit, maximum in zip("天时分秒", (36500, 23, 59, 59)):
            spin = QSpinBox()
            spin.setRange(0, maximum)
            spin.setSuffix(" " + unit)
            spin.valueChanged.connect(self.offset_changed)
            self.amounts.append(spin)
        self.form.addRow("整体偏移", line(self.direction, *self.amounts))
        self.fields = {k: QCheckBox(v) for k, v in NAMES.items()}
        self.fields["taken"].setChecked(True)
        if not supports_created_time_write():
            self.fields["created"].setDisabled(True)
            self.fields["created"].setText("创建时间（仅 Windows 可写）")
        for box in self.fields.values():
            box.toggled.connect(self.clear)
        self.form.addRow("分别偏移", line(*self.fields.values()))
        self.fill = QComboBox()
        self.fill.addItem("跳过", "")
        for key in ("digitized", "image", "modified"):
            self.fill.addItem("根据" + NAMES[key] + "补写", key)
        self.fill.currentIndexChanged.connect(self.clear)
        self.form.addRow("缺少拍摄时间", self.fill)
        self.output = self.folder("副本目录（留空原地修改）")
        self.warning.setText("仅 JPEG 支持 EXIF 写入。原地修改会替换原件。")

    def set_files(self, paths):
        self.paths = tuple(paths)
        self.file_count.setText(f"已选 {len(paths)} 张" if paths else "使用目录")
        self.clear()

    def choose_files(self):
        patterns = " ".join("*" + x for x in sorted(SUPPORTED_PHOTO_EXTENSIONS))
        names, _ = QFileDialog.getOpenFileNames(
            self, "选择照片", "", f"照片 ({patterns})"
        )
        if names:
            self.set_files(list(map(Path, names)))

    def request(self):
        days, hours, minutes, seconds = [
            s.value() * (1 if not self.direction.currentIndex() else -1)
            for s in self.amounts
        ]
        active = {k for k, box in self.fields.items() if box.isChecked()}
        return build_time_shift_request(
            selected_files=self.paths,
            selected_directory=None if self.paths else directory(self.source),
            offset_days=days,
            offset_hours=hours,
            offset_minutes=minutes,
            offset_seconds=seconds,
            update_created_at="created" in active,
            update_modified_at="modified" in active,
            update_taken_at="taken" in active,
            extra=tuple(k for k in ("digitized", "image") if k in active),
            output=directory(self.output) if self.output.text() else None,
            fill=self.fill.currentData(),
        )

    def columns(self, p):
        cols = [("文件名", lambda r: r.name), ("状态", lambda r: r.status)]
        for key in p.request.fields:
            for after in (False, True):
                cols.append(
                    (
                        NAMES[key] + ("目标" if after else "原值"),
                        lambda r, k=key, a=after: str(r.value(k, a) or "—"),
                    )
                )
        return cols + [("说明", lambda r: r.message), ("路径", lambda r: str(r.path))]

    def describe(self, p):
        return (
            f"共 {p.total} 张 · 将修改 {p.process_count} 张 · "
            f"{', '.join(NAMES[k] for k in p.request.fields)}"
            f" · {p.request.output or '原地修改'}"
        )

    def confirm(self, p):
        return dialogs.confirm_time_shift(self, self.describe(p))
