"""Overview of the descriptors used in the analysis: rename or remove them everywhere."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)


class DescriptorManager(QDialog):
    """Tree of descriptor → values with how many events use them."""

    dashboardRenamed = Signal(str, object, str, object)  # name, value|None, new name, new value|None

    def __init__(self, manager, dashboard_provider, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Descriptores usados en el análisis")
        self.resize(560, 480)
        self.manager = manager
        self.dashboard_provider = dashboard_provider

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Descriptor / valor", "Eventos", ""])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        self.tree.itemDoubleClicked.connect(lambda *_: self.rename())

        self.rename_button = QPushButton("Renombrar…")
        self.rename_button.clicked.connect(self.rename)
        self.remove_button = QPushButton("Quitar de los eventos…")
        self.remove_button.clicked.connect(self.remove)
        close = QPushButton("Cerrar")
        close.clicked.connect(self.close)
        self.update_dashboard = QCheckBox("Al renombrar, cambiarlo también en el tablero")
        self.update_dashboard.setChecked(True)

        buttons = QHBoxLayout()
        buttons.addWidget(self.rename_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Renombrar un valor con el nombre de otro existente los fusiona. "
                                "Los cambios se pueden deshacer con Ctrl+Z."))
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.update_dashboard)
        layout.addLayout(buttons)
        manager.eventsChanged.connect(self.refresh)
        self.refresh()

    def _dashboard_values(self):
        dashboard = self.dashboard_provider()
        return {d.label: [o.label for o in d.options] for d in dashboard.descriptors()} if dashboard else {}

    def refresh(self):
        selected = self._selection()
        usage = self.manager.qualifier_usage()
        in_dashboard = self._dashboard_values()
        self.tree.clear()
        for name in sorted(set(usage) | set(in_dashboard), key=str.lower):
            values = usage.get(name, {})
            top = QTreeWidgetItem([name, str(sum(values.values())), "tablero" if name in in_dashboard else ""])
            top.setData(0, Qt.UserRole, (name, None))
            font = top.font(0)
            font.setBold(True)
            top.setFont(0, font)
            self.tree.addTopLevelItem(top)
            ordered = list(in_dashboard.get(name, []))  # dashboard order first, then the rest
            ordered += sorted((v for v in values if v not in ordered), key=str.lower)
            for value in ordered:
                child = QTreeWidgetItem([value, str(values.get(value, 0)),
                                         "" if value in in_dashboard.get(name, []) else "fuera del tablero"])
                child.setData(0, Qt.UserRole, (name, value))
                top.addChild(child)
                if selected == (name, value):
                    self.tree.setCurrentItem(child)
            if selected == (name, None):
                self.tree.setCurrentItem(top)
            top.setExpanded(True)
        self._update_buttons()

    def _selection(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    def _update_buttons(self):
        has = self._selection() is not None
        self.rename_button.setEnabled(has)
        self.remove_button.setEnabled(has)

    def rename(self):
        selection = self._selection()
        if not selection:
            return
        name, value = selection
        if value is None:
            new, ok = QInputDialog.getText(self, "Renombrar descriptor", f"Nuevo nombre para «{name}»:", text=name)
            new = new.strip()
            if not ok or not new or new == name:
                return
            self.manager.rename_qualifier(name, new)
            if self.update_dashboard.isChecked():
                self.dashboardRenamed.emit(name, None, new, None)
        else:
            new, ok = QInputDialog.getText(self, "Renombrar valor", f"Nuevo valor en lugar de «{value}» ({name}):",
                                           text=value)
            new = new.strip()
            if not ok or not new or new == value:
                return
            self.manager.rename_qualifier(name, name, value, new)
            if self.update_dashboard.isChecked():
                self.dashboardRenamed.emit(name, value, name, new)

    def remove(self):
        selection = self._selection()
        if not selection:
            return
        name, value = selection
        usage = self.manager.qualifier_usage().get(name, {})
        count = usage.get(value, 0) if value is not None else sum(usage.values())
        what = f"el valor «{value}» de «{name}»" if value is not None else f"el descriptor «{name}»"
        if not count:
            QMessageBox.information(self, "Quitar", f"Ningún evento usa {what}.")
            return
        answer = QMessageBox.question(self, "Quitar de los eventos",
                                      f"¿Quitar {what} de {count} eventos?\n\nEl tablero no cambia.",
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self.manager.remove_qualifier(name, value)
