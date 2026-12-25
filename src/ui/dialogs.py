from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QInputDialog, QMessageBox, QWidget


def show_info(parent: QWidget, title: str, message: str) -> None:
    QMessageBox.information(parent, title, message)


def show_warning(parent: QWidget, title: str, message: str) -> None:
    QMessageBox.warning(parent, title, message)


def confirm_time_shift(parent: QWidget, summary: str) -> bool:
    return _confirm_dialog(
        parent=parent,
        title="确认执行时间修改",
        message=f"请确认将按预览结果批量修改照片时间。\n\n{summary}",
        icon=QMessageBox.Icon.Question,
    )


def confirm_cleanup(
    parent: QWidget, summary: str, permanent_delete: bool, count: int
) -> bool:
    if permanent_delete:
        dialog = QInputDialog(parent)
        dialog.setWindowTitle("永久删除不可恢复")
        dialog.setLabelText(f"{summary}\n请输入「永久删除」以确认，文件无法找回。")
        dialog.setOkButtonText(f"永久删除 {count} 个文件")
        dialog.setCancelButtonText("取消")
        return bool(dialog.exec() and dialog.textValue() == "永久删除")
    return _confirm_dialog(
        parent=parent,
        title="确认移入回收站",
        message=summary,
        icon=QMessageBox.Icon.Question,
    )


def _confirm_dialog(
    *,
    parent: QWidget,
    title: str,
    message: str,
    icon: QMessageBox.Icon,
) -> bool:
    dialog = QMessageBox(parent)
    dialog.setWindowTitle(title)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(message)
    dialog.setIcon(icon)
    dialog.setStandardButtons(
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
    )
    dialog.setDefaultButton(QMessageBox.StandardButton.No)
    return dialog.exec() == QMessageBox.StandardButton.Yes


def confirm_move(parent, summary):
    return _confirm_dialog(
        parent=parent,
        title="确认移动文件",
        message=summary,
        icon=QMessageBox.Icon.Question,
    )
