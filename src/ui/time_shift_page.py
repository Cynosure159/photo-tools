from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QThread
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from src.models.time_shift import TimeShiftPreviewRecord, TimeShiftRequest
from src.tasks.time_shift import (
    build_time_shift_request,
    execute_time_shift,
    generate_preview,
)
from src.ui.dialogs import confirm_time_shift, show_info, show_warning
from src.ui.workers import TaskWorker


class TimeShiftPage(QWidget):
    def __init__(self) -> None:
        super().__init__()

        self.selected_files: list[Path] = []
        self.selected_directory: Path | None = None
        self.preview_ready = False
        self.last_request: TimeShiftRequest | None = None
        self.preview_records: list[TimeShiftPreviewRecord] = []
        self.task_thread: QThread | None = None
        self.task_worker: TaskWorker | None = None

        root_layout = QVBoxLayout(self)
        root_layout.addWidget(self._build_intro())

        content_layout = QHBoxLayout()
        content_layout.addWidget(self._build_controls(), 1)
        content_layout.addWidget(self._build_preview_area(), 2)
        root_layout.addLayout(content_layout)

        self._refresh_actions()

    def _selected_field_checkboxes(self) -> tuple[QCheckBox, ...]:
        return (
            self.update_created_checkbox,
            self.update_modified_checkbox,
            self.update_taken_checkbox,
        )

    def _offset_spinboxes(self) -> tuple[QSpinBox, ...]:
        return (
            self.days_spin,
            self.hours_spin,
            self.minutes_spin,
            self.seconds_spin,
        )

    def _build_intro(self) -> QGroupBox:
        box = QGroupBox("批量修改照片时间")
        layout = QVBoxLayout(box)
        layout.addWidget(
            QLabel(
                "按“选择输入 -> 配置偏移 -> 生成预览 -> 二次确认 -> 执行”的流程工作。"
            )
        )
        layout.addWidget(QLabel("支持按当前预览结果批量写入照片时间信息。"))
        return box

    def _build_controls(self) -> QGroupBox:
        box = QGroupBox("输入与配置")
        layout = QVBoxLayout(box)

        input_box = QGroupBox("选择输入")
        input_layout = QVBoxLayout(input_box)

        button_row = QHBoxLayout()
        self.select_files_button = QPushButton("选择文件")
        self.select_folder_button = QPushButton("选择文件夹")
        self.clear_input_button = QPushButton("清空输入")
        self.select_files_button.clicked.connect(self._choose_files)
        self.select_folder_button.clicked.connect(self._choose_directory)
        self.clear_input_button.clicked.connect(self._clear_input)
        button_row.addWidget(self.select_files_button)
        button_row.addWidget(self.select_folder_button)
        button_row.addWidget(self.clear_input_button)
        input_layout.addLayout(button_row)

        self.input_summary_label = QLabel("尚未选择文件或文件夹。")
        self.input_summary_label.setWordWrap(True)
        input_layout.addWidget(self.input_summary_label)

        self.selected_list = QListWidget()
        self.selected_list.setMinimumHeight(140)
        input_layout.addWidget(self.selected_list)
        layout.addWidget(input_box)

        config_box = QGroupBox("偏移量与字段")
        config_layout = QFormLayout(config_box)

        offset_grid = QGridLayout()
        self.days_spin = self._create_offset_spinbox("天")
        self.hours_spin = self._create_offset_spinbox("小时")
        self.minutes_spin = self._create_offset_spinbox("分钟")
        self.seconds_spin = self._create_offset_spinbox("秒")
        offset_grid.addWidget(QLabel("天"), 0, 0)
        offset_grid.addWidget(self.days_spin, 0, 1)
        offset_grid.addWidget(QLabel("小时"), 0, 2)
        offset_grid.addWidget(self.hours_spin, 0, 3)
        offset_grid.addWidget(QLabel("分钟"), 1, 0)
        offset_grid.addWidget(self.minutes_spin, 1, 1)
        offset_grid.addWidget(QLabel("秒"), 1, 2)
        offset_grid.addWidget(self.seconds_spin, 1, 3)
        config_layout.addRow("时间偏移", offset_grid)

        field_row = QHBoxLayout()
        self.update_created_checkbox = QCheckBox("创建时间")
        self.update_modified_checkbox = QCheckBox("修改时间")
        self.update_taken_checkbox = QCheckBox("拍摄时间")
        self.update_modified_checkbox.setChecked(True)
        for checkbox in self._selected_field_checkboxes():
            checkbox.stateChanged.connect(self._on_parameters_changed)
            field_row.addWidget(checkbox)
        field_row.addStretch()
        config_layout.addRow("修改字段", field_row)

        for spinbox in self._offset_spinboxes():
            spinbox.valueChanged.connect(self._on_parameters_changed)

        self.preview_button = QPushButton("生成预览")
        self.execute_button = QPushButton("执行修改")
        self.preview_button.clicked.connect(self._generate_preview)
        self.execute_button.clicked.connect(self._execute)

        action_row = QHBoxLayout()
        action_row.addWidget(self.preview_button)
        action_row.addWidget(self.execute_button)
        layout.addWidget(config_box)
        layout.addLayout(action_row)
        layout.addStretch()
        return box

    def _build_preview_area(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        preview_box = QGroupBox("预览结果")
        preview_layout = QVBoxLayout(preview_box)
        self.preview_summary_label = QLabel("生成预览后，将在这里展示逐文件对比。")
        self.preview_summary_label.setWordWrap(True)
        preview_layout.addWidget(self.preview_summary_label)

        filter_row = QHBoxLayout()
        self.preview_filter_edit = QLineEdit()
        self.preview_filter_edit.setPlaceholderText("搜索文件名或路径")
        self.preview_filter_edit.textChanged.connect(self._apply_preview_filter)
        self.preview_filter_status = QComboBox()
        self.preview_filter_status.addItems(["全部状态", "待执行", "不可执行"])
        self.preview_filter_status.currentTextChanged.connect(self._apply_preview_filter)
        filter_row.addWidget(self.preview_filter_edit)
        filter_row.addWidget(self.preview_filter_status)
        preview_layout.addLayout(filter_row)

        self.preview_table = QTableWidget(0, 10)
        self.preview_table.setHorizontalHeaderLabels(
            [
                "文件名",
                "路径",
                "原创建时间",
                "新创建时间",
                "原修改时间",
                "新修改时间",
                "原拍摄时间",
                "新拍摄时间",
                "状态",
                "备注",
            ]
        )
        self.preview_table.horizontalHeader().setStretchLastSection(True)
        self.preview_table.verticalHeader().setVisible(False)
        self.preview_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.preview_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.preview_table.setSortingEnabled(True)
        preview_layout.addWidget(self.preview_table)
        layout.addWidget(preview_box, 3)

        result_box = QGroupBox("状态与结果")
        result_layout = QVBoxLayout(result_box)
        self.status_label = QLabel("状态：等待输入")
        self.status_label.setWordWrap(True)
        result_layout.addWidget(self.status_label)

        self.result_text = QTextEdit()
        self.result_text.setReadOnly(True)
        self.result_text.setPlaceholderText("执行摘要、失败原因和后续结果将在这里展示。")
        result_layout.addWidget(self.result_text)
        layout.addWidget(result_box, 1)

        return container

    def _create_offset_spinbox(self, suffix: str) -> QSpinBox:
        spinbox = QSpinBox()
        spinbox.setRange(-9999, 9999)
        spinbox.setSuffix(f" {suffix}")
        return spinbox

    def _choose_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择待处理照片",
            "",
            (
                "Images (*.jpg *.jpeg *.png *.heic *.tif *.tiff *.arw *.cr2 *.nef"
                " *.dng);;All Files (*)"
            ),
        )
        if not files:
            return

        self.selected_files = [Path(file) for file in files]
        self.selected_directory = None
        self._fill_input_list()
        self._mark_preview_stale("已选择文件，等待生成预览。")

    def _choose_directory(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "选择待扫描文件夹")
        if not directory:
            return

        self.selected_directory = Path(directory)
        self.selected_files = []
        self._fill_input_list()
        self._mark_preview_stale("已选择文件夹，等待生成预览。")

    def _clear_input(self) -> None:
        self.selected_files = []
        self.selected_directory = None
        self.selected_list.clear()
        self.input_summary_label.setText("尚未选择文件或文件夹。")
        self._clear_preview("状态：等待输入")

    def _fill_input_list(self) -> None:
        self.selected_list.clear()

        if self.selected_files:
            for file_path in self.selected_files:
                QListWidgetItem(str(file_path), self.selected_list)
            self.input_summary_label.setText(
                f"已选择 {len(self.selected_files)} 个文件。"
            )
            return

        if self.selected_directory is not None:
            QListWidgetItem(str(self.selected_directory), self.selected_list)
            self.input_summary_label.setText(
                f"已选择文件夹：{self.selected_directory}"
            )

    def _has_input(self) -> bool:
        return bool(self.selected_files) or self.selected_directory is not None

    def _has_selected_fields(self) -> bool:
        return any(
            checkbox.isChecked() for checkbox in self._selected_field_checkboxes()
        )

    def _has_offset(self) -> bool:
        return any(spinbox.value() != 0 for spinbox in self._offset_spinboxes())

    def _preview_allowed(self) -> bool:
        return self._has_input() and self._has_selected_fields() and self._has_offset()

    def _refresh_actions(self) -> None:
        self.preview_button.setEnabled(self._preview_allowed())
        self.execute_button.setEnabled(
            self.preview_ready
            and any(record.status == "待执行" for record in self.preview_records)
        )

    def _on_parameters_changed(self) -> None:
        if self.preview_ready:
            self._mark_preview_stale("参数已变化，请重新生成预览。")
        else:
            self._refresh_actions()

    def _mark_preview_stale(self, status: str) -> None:
        self._reset_preview_state()
        self.status_label.setText(f"状态：{status}")
        self.result_text.clear()
        self.preview_summary_label.setText("当前预览已失效，请重新生成。")
        self._refresh_actions()

    def _clear_preview(self, status: str) -> None:
        self._reset_preview_state()
        self.preview_table.setRowCount(0)
        self.preview_summary_label.setText("生成预览后，将在这里展示逐文件对比。")
        self.status_label.setText(status)
        self.result_text.clear()
        self._refresh_actions()

    def _generate_preview(self) -> None:
        if not self._preview_allowed():
            show_warning(
                self,
                "参数不完整",
                "请先选择输入、勾选至少一个字段，并设置非零偏移量。",
            )
            return

        request = self._build_request()
        if not request.paths:
            self._clear_preview("状态：未找到可处理照片")
            show_warning(self, "未找到照片", "所选文件夹中没有可处理的照片文件。")
            return

        self._set_busy(True, "状态：正在生成预览…")
        self._start_task(
            lambda: generate_preview(request),
            lambda records: self._finish_time_preview(request, records),
        )

    def _finish_time_preview(
        self, request: TimeShiftRequest, preview_records: list[TimeShiftPreviewRecord]
    ) -> None:
        self.last_request = request
        self.preview_records = preview_records
        self.preview_ready = True
        executable_count, blocked_count = self._preview_counts()
        self._populate_preview_table(self.preview_records)
        self.preview_summary_label.setText(
            self._preview_summary_text(executable_count, blocked_count)
        )
        self.status_label.setText("状态：预览已生成，等待确认执行")
        self.result_text.setPlainText(
            self._preview_result_text(executable_count, blocked_count)
        )
        self._set_busy(False)

    def _execute(self) -> None:
        if not self.preview_ready or self.last_request is None:
            show_warning(self, "尚未预览", "请先生成预览，再执行修改。")
            return

        executable_count, _ = self._preview_counts()
        if executable_count == 0:
            show_warning(
                self,
                "没有可执行项",
                "当前预览中的文件都不可执行，请调整字段或输入后重试。",
            )
            return
        summary = (
            f"输入来源：{self._input_description()}\n"
            f"偏移量：{self._offset_description()}\n"
            f"修改字段：{self._field_description()}\n"
            f"预览记录：{self.preview_table.rowCount()} 条\n"
            f"可执行：{executable_count} 条"
        )
        if not confirm_time_shift(self, summary):
            self.status_label.setText("状态：用户取消执行")
            return

        self.status_label.setText("状态：执行中")
        self._set_busy(True, "状态：正在执行…")
        self._start_task(
            lambda: execute_time_shift(self.last_request, self.preview_records),
            self._finish_time_execution,
        )

    def _finish_time_execution(self, result) -> None:
        self.status_label.setText("状态：执行完成")
        self.result_text.setPlainText(self._execution_result_text(result))
        self._reset_preview_state()
        self.preview_table.setRowCount(0)
        self.preview_summary_label.setText("执行完成。需要再次处理时，请重新生成预览。")
        self._set_busy(False)
        show_info(
            self,
            "执行完成",
            "成功 "
            f"{result.succeeded} 条，失败 {result.failed} 条，"
            f"跳过 {result.skipped} 条。",
        )

    def _start_task(self, function, callback) -> None:
        thread = QThread(self)
        worker = TaskWorker(function)
        worker.finished.connect(callback)
        worker.finished.connect(thread.quit)
        worker.failed.connect(self._task_failed)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(lambda: self._clear_task_refs(thread))
        self.task_thread, self.task_worker = thread, worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        thread.start()

    def _clear_task_refs(self, thread: QThread) -> None:
        if self.task_thread is thread:
            self.task_thread = None
            self.task_worker = None

    def _task_failed(self, message: str) -> None:
        self._set_busy(False)
        self._clear_preview("状态：任务失败")
        show_warning(self, "任务失败", message)

    def _set_busy(self, busy: bool, status: str | None = None) -> None:
        buttons = (
            self.select_files_button,
            self.select_folder_button,
            self.clear_input_button,
            self.preview_button,
            self.execute_button,
        )
        for button in buttons:
            button.setEnabled(not busy)
        if status:
            self.status_label.setText(status)
        if not busy:
            self._refresh_actions()

    def _apply_preview_filter(self) -> None:
        query = self.preview_filter_edit.text().casefold()
        status = self.preview_filter_status.currentText()
        for row in range(self.preview_table.rowCount()):
            values = [self.preview_table.item(row, col).text() for col in (0, 1, 8)]
            matches_query = (
                not query
                or query in values[0].casefold()
                or query in values[1].casefold()
            )
            visible = matches_query and (
                status == "全部状态" or values[2] == status
            )
            self.preview_table.setRowHidden(row, not visible)

    def _build_request(self) -> TimeShiftRequest:
        return build_time_shift_request(
            selected_files=self.selected_files,
            selected_directory=self.selected_directory,
            offset_days=self.days_spin.value(),
            offset_hours=self.hours_spin.value(),
            offset_minutes=self.minutes_spin.value(),
            offset_seconds=self.seconds_spin.value(),
            update_created_at=self.update_created_checkbox.isChecked(),
            update_modified_at=self.update_modified_checkbox.isChecked(),
            update_taken_at=self.update_taken_checkbox.isChecked(),
        )

    def _populate_preview_table(
        self, records: list[TimeShiftPreviewRecord]
    ) -> None:
        self.preview_table.setRowCount(len(records))
        for row_index, record in enumerate(records):
            for column_index, value in enumerate(self._record_to_row(record)):
                item = QTableWidgetItem(value)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if record.status == "不可执行":
                    item.setForeground(Qt.GlobalColor.darkRed)
                self.preview_table.setItem(row_index, column_index, item)

    def _preview_summary_text(
        self, executable_count: int, blocked_count: int
    ) -> str:
        return (
            f"已生成 {len(self.preview_records)} 条预览记录，"
            f"可执行 {executable_count} 条，不可执行 {blocked_count} 条。"
        )

    def _preview_result_text(
        self, executable_count: int, blocked_count: int
    ) -> str:
        return (
            "预览完成\n"
            f"- 输入来源：{self._input_description()}\n"
            f"- 偏移量：{self._offset_description()}\n"
            f"- 修改字段：{self._field_description()}\n"
            f"- 可执行：{executable_count}\n"
            f"- 不可执行：{blocked_count}\n"
            "- 执行阶段会逐文件处理，失败项不会中断整个任务。"
        )

    def _execution_result_text(self, result) -> str:
        return (
            "执行完成\n"
            f"- 总记录数：{result.total}\n"
            f"- 成功：{result.succeeded}\n"
            f"- 失败：{result.failed}\n"
            f"- 跳过：{result.skipped}\n"
            + self._format_execution_details(result.records)
        )

    def _record_to_row(self, record: TimeShiftPreviewRecord) -> list[str]:
        return [
            record.name,
            str(record.path),
            self._format_datetime(record.before_created_at),
            self._format_datetime(
                record.after_created_at,
                enabled=self.update_created_checkbox.isChecked(),
            ),
            self._format_datetime(record.before_modified_at),
            self._format_datetime(
                record.after_modified_at,
                enabled=self.update_modified_checkbox.isChecked(),
            ),
            self._format_datetime(record.before_taken_at),
            self._format_datetime(
                record.after_taken_at,
                enabled=self.update_taken_checkbox.isChecked(),
            ),
            record.status,
            record.message,
        ]

    def _input_description(self) -> str:
        if self.selected_files:
            return f"{len(self.selected_files)} 个文件"
        if self.selected_directory is not None:
            return f"文件夹 {self.selected_directory}"
        return "未选择"

    def _offset_description(self) -> str:
        parts: list[str] = []
        mapping = [
            (self.days_spin.value(), "天"),
            (self.hours_spin.value(), "小时"),
            (self.minutes_spin.value(), "分钟"),
            (self.seconds_spin.value(), "秒"),
        ]
        for value, unit in mapping:
            if value:
                parts.append(f"{value:+d} {unit}")
        return " ".join(parts) if parts else "0"

    def _field_description(self) -> str:
        labels: list[str] = []
        if self.update_created_checkbox.isChecked():
            labels.append("创建时间")
        if self.update_modified_checkbox.isChecked():
            labels.append("修改时间")
        if self.update_taken_checkbox.isChecked():
            labels.append("拍摄时间")
        return "、".join(labels) if labels else "未选择"

    def _format_datetime(
        self,
        value: datetime | None,
        *,
        enabled: bool = True,
    ) -> str:
        if not enabled:
            return "不修改"
        if value is None:
            return "-"
        return value.strftime("%Y-%m-%d %H:%M:%S")

    def _reset_preview_state(self) -> None:
        self.preview_ready = False
        self.last_request = None
        self.preview_records = []

    def _preview_counts(self) -> tuple[int, int]:
        executable_count = sum(
            1 for record in self.preview_records if record.status == "待执行"
        )
        blocked_count = len(self.preview_records) - executable_count
        return executable_count, blocked_count

    def _format_execution_details(self, records: tuple) -> str:
        lines: list[str] = []
        for record in records:
            if record.status == "成功":
                continue
            lines.append(f"- {record.path.name}：{record.status}，{record.message}")

        if not lines:
            return "\n- 所有可执行文件均已按预览结果完成写入。"
        return "\n- 异常与跳过项：\n" + "\n".join(lines)
