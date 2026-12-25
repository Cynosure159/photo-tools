from PyQt6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    pyqtSignal,
)

from src.models.batch import State


class Records(QAbstractTableModel):
    toggle = pyqtSignal(object, bool)

    def __init__(self):
        super().__init__()
        self.rows = ()
        self.columns = []
        self.locked = False

    def bind(self, rows, columns):
        self.beginResetModel()
        self.rows = rows
        self.columns = columns
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, i, orientation, role):
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
        ):
            return self.columns[i][0]
        return None

    def flags(self, index):
        flags = super().flags(index)
        if index.column() == 0 and not self.locked and self.rows[index.row()].editable:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def setData(self, index, value, role):
        if (
            role == Qt.ItemDataRole.CheckStateRole
            and self.flags(index) & Qt.ItemFlag.ItemIsUserCheckable
        ):
            self.toggle.emit(
                {self.rows[index.row()].path}, value == Qt.CheckState.Checked.value
            )
            return True
        return False

    def data(self, index, role):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return self.columns[index.column()][1](row)
        if role == Qt.ItemDataRole.ToolTipRole:
            return row.details()
        if (
            role == Qt.ItemDataRole.CheckStateRole
            and index.column() == 0
            and row.editable
        ):
            return (
                Qt.CheckState.Checked
                if row.state == State.READY
                else Qt.CheckState.Unchecked
            )
        return None


class ViewFilter(QSortFilterProxyModel):
    query = ""
    state = None

    def filterAcceptsRow(self, i, parent):
        row = self.sourceModel().rows[i]
        return (not self.state or self.state == row.state) and (
            not self.query or self.query in str(row.path).casefold()
        )

    def record(self, index):
        return self.sourceModel().rows[self.mapToSource(index).row()]
