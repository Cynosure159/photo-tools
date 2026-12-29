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

    order = (-1, Qt.SortOrder.AscendingOrder)
    original = ()

    def bind(self, rows, columns, sorting=False):
        self.original = rows
        column, direction = self.order
        if 0 <= column < len(columns):
            rows = sorted(
                rows,
                key=columns[column][1],
                reverse=direction == Qt.SortOrder.DescendingOrder,
            )
        if sorting:
            self.layoutAboutToBeChanged.emit()
            old = self.persistentIndexList()
            paths = [self.rows[idx.row()].path for idx in old]
            self.rows = rows
            if old:
                lookup = {row.path: i for i, row in enumerate(rows)}
                self.changePersistentIndexList(
                    old,
                    [
                        self.index(lookup[path], idx.column())
                        for path, idx in zip(paths, old)
                    ],
                )
            self.layoutChanged.emit()
            return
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

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        source = self.sourceModel()
        if source and source.order != (column, order):
            source.order = column, order
            source.bind(source.original, source.columns, sorting=True)

    def filterAcceptsRow(self, i, parent):
        row = self.sourceModel().rows[i]
        return (not self.state or self.state == row.state) and (
            not self.query
            or self.query in str(row.path).casefold()
            or bool(row.target and self.query in str(row.target).casefold())
        )

    def record(self, index):
        return self.sourceModel().rows[self.mapToSource(index).row()]
