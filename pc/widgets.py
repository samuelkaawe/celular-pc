# -*- coding: utf-8 -*-
"""Peças de interface: captura de tecla, menu de apps (Launcher) e barra do Modo PC (Dock)."""
import time

from PySide6.QtCore import Qt, QTimer, Signal, QSize, QPoint
from PySide6.QtGui import QIcon, QPixmap, QColor
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame, QLineEdit,
                               QListWidget, QListWidgetItem, QListView, QToolButton, QMenu)

from mapper import Pad

MOUSE_NAMES = {Qt.MouseButton.LeftButton: "Mouse1", Qt.MouseButton.RightButton: "Mouse2",
               Qt.MouseButton.MiddleButton: "Mouse3", Qt.MouseButton.BackButton: "Mouse4",
               Qt.MouseButton.ForwardButton: "Mouse5"}


def key_name(k):
    try:
        return Qt.Key(k).name.replace("Key_", "")
    except (ValueError, AttributeError):
        return str(k)


class KeyCapture(QDialog):
    """Janelinha que espera você apertar uma tecla, clicar o mouse, girar a roda ou apertar um botão do controle."""

    def __init__(self, parent, text):
        super().__init__(parent)
        self.setWindowTitle("Mapear")
        self.setMinimumWidth(360)
        self.result_name = None
        v = QVBoxLayout(self)
        lab = QLabel(text + "\n\n(tecla, clique do mouse, roda do mouse ou botão do controle)")
        lab.setWordWrap(True)
        v.addWidget(lab)
        b = QPushButton("Cancelar")
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(self.reject)
        v.addWidget(b)
        self.pad = Pad()
        self.prev = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(30)

    def finish(self, name):
        self.result_name = name
        self.timer.stop()
        self.accept()

    def keyPressEvent(self, e):
        if not e.isAutoRepeat():
            self.finish(key_name(e.key()))

    def mousePressEvent(self, e):
        self.finish(MOUSE_NAMES.get(e.button(), "Mouse1"))

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy:
            self.finish("WheelUp" if dy > 0 else "WheelDown")

    def poll(self):
        s = self.pad.poll()
        cur = set(s[0]) if s else set()
        if self.prev is None:
            self.prev = cur   # ignora botões que já estavam apertados ao abrir
            return
        new = cur - self.prev
        self.prev = cur
        if new:
            self.finish(sorted(new)[0])


def blank_icon(size=52):
    pm = QPixmap(size, size)
    pm.fill(QColor("#2A3441"))
    return QIcon(pm)


class Launcher(QFrame):
    """Menu de apps do celular (como o menu Apps do DeX)."""
    launch = Signal(str)
    pin = Signal(str)

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("launcher")
        self.apps = []      # [(nome, pacote)]
        self.icons = {}     # pacote -> QIcon
        v = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar apps...")
        self.search.textChanged.connect(self.refill)
        v.addWidget(self.search)
        self.list = QListWidget()
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setIconSize(QSize(52, 52))
        self.list.setGridSize(QSize(100, 96))
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setWordWrap(True)
        self.list.setUniformItemSizes(True)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.menu)
        self.list.itemClicked.connect(self.clicked)
        v.addWidget(self.list)
        hint = QLabel("Clique para abrir no celular • botão direito para fixar na barra")
        hint.setObjectName("hint")
        v.addWidget(hint)
        self.resize(600, 440)

    def set_apps(self, apps):
        self.apps = [(a["n"], a["p"]) for a in apps]
        self.refill()

    def set_icon(self, pkg, img):
        self.icons[pkg] = QIcon(QPixmap.fromImage(img))
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == pkg:
                it.setIcon(self.icons[pkg])

    def refill(self, *_):
        q = self.search.text().strip().lower()
        self.list.clear()
        for name, pkg in self.apps:
            if q and q not in name.lower():
                continue
            it = QListWidgetItem(self.icons.get(pkg) or blank_icon(), name)
            it.setData(Qt.ItemDataRole.UserRole, pkg)
            it.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.list.addItem(it)

    def clicked(self, it):
        self.hide()
        self.launch.emit(it.data(Qt.ItemDataRole.UserRole))

    def menu(self, pos):
        it = self.list.itemAt(pos)
        if not it:
            return
        m = QMenu(self)
        a = m.addAction("Fixar na barra")
        if m.exec(self.list.mapToGlobal(pos)) == a:
            self.pin.emit(it.data(Qt.ItemDataRole.UserRole))

    def popup_above(self, widget):
        self.search.clear()
        self.refill()
        top = widget.mapToGlobal(QPoint(0, 0))
        self.move(top.x(), max(0, top.y() - self.height() - 6))
        self.show()
        self.search.setFocus()


class Dock(QFrame):
    """Barra de baixo do Modo PC: Apps, botões do Android, apps fixados, bateria, relógio."""
    apps_clicked = Signal()
    action = Signal(str)       # nome de ação do celular (back, home, ...)
    launch = Signal(str)
    unpin = Signal(str)
    game = Signal()
    landscape = Signal()
    panel = Signal()
    leave = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("dock")
        self.setFixedHeight(56)
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 6, 10, 6)
        h.setSpacing(6)
        self.btn_apps = self.button("▦ Apps", self.apps_clicked.emit)
        h.addWidget(self.btn_apps)
        h.addWidget(self.button("◀", lambda: self.action.emit("back"), "Voltar"))
        h.addWidget(self.button("●", lambda: self.action.emit("home"), "Início"))
        h.addWidget(self.button("■", lambda: self.action.emit("recents"), "Recentes"))
        self.pins = QHBoxLayout()
        self.pins.setSpacing(4)
        h.addLayout(self.pins)
        h.addStretch(1)
        self.bat = QLabel("")
        h.addWidget(self.bat)
        h.addWidget(self.button("Vol −", lambda: self.action.emit("voldown")))
        h.addWidget(self.button("Vol +", lambda: self.action.emit("volup")))
        h.addWidget(self.button("Notificações", lambda: self.action.emit("notifications")))
        h.addWidget(self.button("Paisagem", self.landscape.emit, "Forçar o celular em paisagem"))
        h.addWidget(self.button("Jogo", self.game.emit, "Mapeamento de teclado/mouse/controle (F10)"))
        h.addWidget(self.button("Painel", self.panel.emit, "Mostrar/ocultar o painel lateral"))
        self.clock = QLabel("")
        self.clock.setStyleSheet("font-weight:600;")
        h.addWidget(self.clock)
        h.addWidget(self.button("Sair do Modo PC", self.leave.emit))
        self.t = QTimer(self)
        self.t.timeout.connect(self.tick)
        self.t.start(5000)
        self.tick()

    def button(self, text, fn, tip=""):
        b = QPushButton(text)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tip:
            b.setToolTip(tip)
        b.clicked.connect(lambda *_: fn())
        return b

    def tick(self):
        self.clock.setText(time.strftime("%H:%M"))

    def set_status(self, st):
        b = st.get("bat", -1)
        if b is not None and b >= 0:
            self.bat.setText(("⚡ " if st.get("chg") else "🔋 ") + "%d%%" % b)

    def set_pins(self, pins, names, icons):
        while self.pins.count():
            it = self.pins.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
        for pkg in pins:
            b = QToolButton()
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setIconSize(QSize(32, 32))
            b.setIcon(icons.get(pkg) or blank_icon(32))
            b.setToolTip(names.get(pkg, pkg))
            b.clicked.connect(lambda *_, p=pkg: self.launch.emit(p))
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda pos, p=pkg, w=b: self.pin_menu(w, pos, p))
            self.pins.addWidget(b)

    def pin_menu(self, w, pos, pkg):
        m = QMenu(self)
        a = m.addAction("Desafixar")
        if m.exec(w.mapToGlobal(pos)) == a:
            self.unpin.emit(pkg)
