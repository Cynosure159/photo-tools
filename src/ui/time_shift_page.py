from functools import partial
from pathlib import Path

from PyQt6.QtCore import QDateTime
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QLabel,
    QLineEdit,
    QSpinBox,
)

from src.infrastructure.formats import file_filter
from src.infrastructure.photo_time import (
    supports_created_time_write,
)
from src.models.batch import State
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
        return partial(generate_preview, cache=self.cache, kept=frozenset(self.kept))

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

    def select(self, paths, enabled):
        affected = {r.path for r in self.plan.records if r.editable and r.path in paths}
        if enabled:
            self.kept.difference_update(affected)
        else:
            self.kept.update(affected)
        super().select(paths, enabled)
        self.kept.update(r.path for r in self.plan.records if r.state == State.EXCLUDED)

    def bind(self, plan):
        if plan and plan.finished:
            self.kept.clear()
        if plan and self.kept:
            plan = plan.select(self.kept, False)
        super().bind(plan)
        retrying = bool(plan and not plan.finished and plan.notice)
        self.inputs.setDisabled(retrying or bool(self.job))
        self.preview.setText("新建批次" if retrying else "生成预览")
        if plan and not plan.finished and not retrying:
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
        self.kept = set()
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
        self.reference = QLineEdit()
        self.reference.setPlaceholderText("留空时使用手动偏移")
        self.reference.textChanged.connect(self.clear)
        self.correct = QDateTimeEdit(QDateTime.currentDateTime())
        self.correct.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.correct.dateTimeChanged.connect(self.clear)
        self.form.addRow(
            "参照校时",
            line(
                self.reference,
                button("选参照…", self.choose_ref),
                QLabel("正确时刻"),
                self.correct,
            ),
        )
        self.body = QLineEdit()
        self.body.setPlaceholderText("指定机型和序列号，无序列号请选文件组")
        self.body.textChanged.connect(self.clear)
        self.same = QCheckBox("仅参照机身")
        self.same.setChecked(True)
        self.body.textChanged.connect(
            lambda value: self.same.setDisabled(bool(value.strip()))
        )
        self.same.toggled.connect(self.clear)
        self.follow = QCheckBox("文件修改时间跟随拍摄时间")
        self.follow.toggled.connect(self.clear)
        self.form.addRow(
            "限定机身",
            line(
                self.body,
                button("使用所选机身", self.pick_body),
                self.same,
                self.follow,
            ),
        )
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

    def choose_ref(self):
        name, _ = QFileDialog.getOpenFileName(self, "参照照片", "", file_filter())
        if name:
            self.reference.setText(name)

    def pick_body(self):
        index = self.table.currentIndex()
        if index.isValid():
            t = self.proxy.record(index).timestamps
            if t and t.camera:
                self.same.setChecked(False)
                self.body.setText(t.camera)

    def set_files(self, paths):
        self.kept.clear()
        self.paths = tuple(paths)
        self.file_count.setText(f"已选 {len(paths)} 张" if paths else "使用目录")
        self.clear()

    def choose_files(self):
        names, _ = QFileDialog.getOpenFileNames(self, "选择照片", "", file_filter())
        if names:
            self.set_files(list(map(Path, names)))

    def request(self):
        days, hours, minutes, seconds = [
            s.value() * (1 if not self.direction.currentIndex() else -1)
            for s in self.amounts
        ]
        active = {k for k, box in self.fields.items() if box.isChecked()}
        if self.follow.isChecked():
            active.add("modified")
        ref = Path(self.reference.text()) if self.reference.text() else None
        return build_time_shift_request(
            reference=ref,
            correct=self.correct.dateTime().toPyDateTime().replace(microsecond=0),
            body="@reference"
            if ref and self.same.isChecked() and not self.body.text().strip()
            else self.body.text().strip(),
            follow=self.follow.isChecked(),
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
        return cols + [
            ("机身", lambda r: r.timestamps.camera if r.timestamps else ""),
            ("说明", lambda r: r.message),
            ("路径", lambda r: str(r.path)),
        ]

    def describe(self, p):
        seconds = int(p.request.offset.total_seconds())
        minutes, sec = divmod(abs(seconds), 60)
        hours, minute = divmod(minutes, 60)
        fields = {}
        times = []
        days = 0
        for row in p.records:
            if row.state is not State.READY:
                continue
            crosses = False
            for c in row.changes:
                if c.state is not State.READY:
                    continue
                fields[c.field] = fields.get(c.field, 0) + 1
                before = c.before or (c.after - p.request.offset)
                times.append(before)
                crosses |= before.date() != c.after.date()
            days += crosses
        span = f"{min(times)} 至 {max(times)} · 跨日 {days} 张" if times else ""
        shift = f"{'提前' if seconds < 0 else '推迟'} {hours} 时 {minute} 分 {sec} 秒"
        if p.request.follow and "modified" in fields:
            if len(fields) == 1:
                shift = ""
            shift += " 文件修改时间跟随拍摄时间"
        return (
            f"{shift} "
            f"· {p.request.body or '文件组'} · {span} · "
            f"共 {p.total} 张 · 将修改 {p.process_count} 张 · "
            f"{', '.join(NAMES[k] + str(n) + '张' for k, n in fields.items())}"
            f" · {p.request.output or '原地修改'}"
        )

    def confirm(self, p):
        return dialogs.confirm_time_shift(self, self.describe(p))
