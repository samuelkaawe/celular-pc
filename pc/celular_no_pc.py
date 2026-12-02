# -*- coding: utf-8 -*-
"""Celular no PC v2: tela do celular em tempo real, conexão por Wi-Fi ou USB, mapeamento de
teclado/mouse/controle e Modo PC (menu de apps e barra, estilo DeX)."""
import json
import sys
import threading
import time
from urllib.parse import quote

from PySide6.QtCore import Qt, QSettings, QTimer
from PySide6.QtGui import QShortcut, QKeySequence, QGuiApplication, QIcon
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLineEdit,
                               QPushButton, QLabel, QSlider, QComboBox, QFileDialog, QFrame, QScrollArea,
                               QCheckBox, QInputDialog, QMessageBox)

from mapper import Pad, Profiles
from net import Adb, Net, UsbWorker, PORT
from video import Video
from widgets import Dock, Launcher

STYLE = """
QMainWindow, QWidget { background:#0B0E12; color:#E6EDF3; font-family:'Segoe UI'; font-size:13px; }
QLabel { background:transparent; }
QScrollArea { border:none; }
#side { background:#141A21; }
#sidebox { background:#141A21; }
#dock { background:#141A21; border-top:1px solid #222B36; }
#launcher { background:#141A21; border:1px solid #2A3441; border-radius:10px; }
QPushButton { background:#202A36; border:none; border-radius:8px; padding:9px; }
QPushButton:hover { background:#2A3748; }
QPushButton:pressed { background:#3B82F6; }
QPushButton:checked { background:#3B82F6; }
QPushButton#primary { background:#3B82F6; font-weight:600; }
QPushButton#primary:disabled { background:#27456f; }
QToolButton { background:#202A36; border:none; border-radius:8px; padding:4px; }
QToolButton:hover { background:#2A3748; }
QLineEdit, QComboBox { background:#0F141A; border:1px solid #2A3441; border-radius:8px; padding:7px; }
QListWidget { background:#0F141A; border:1px solid #2A3441; border-radius:8px; }
QListWidget::item:selected, QListWidget::item:hover { background:#202A36; border-radius:8px; }
QCheckBox { background:transparent; spacing:8px; }
QLabel#h { color:#8A97A6; font-size:11px; font-weight:600; margin-top:10px; }
QLabel#hint { color:#7C8794; font-size:11px; }
QLabel#warn { color:#F5A524; font-size:11px; }
QSlider::groove:horizontal { height:4px; background:#2A3441; border-radius:2px; }
QSlider::handle:horizontal { background:#3B82F6; width:14px; margin:-6px 0; border-radius:7px; }
"""


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Celular no PC")
        self.resize(1200, 820)
        self.cfg = QSettings("CelularNoPC", "app")
        self.adb = Adb()
        self.pad = Pad()
        self.profiles = Profiles()
        self.net = None
        self.usbw = None
        self.usb_mode = False
        self.was_connected = False
        self.pc_mode = False
        self.landscape_on = False
        self.last_frames = 0
        self.names = {}
        self.pins = []
        try:
            self.pins = json.loads(self.cfg.value("pins", "[]"))
        except (ValueError, TypeError):
            self.pins = []

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        left = QVBoxLayout()
        left.setSpacing(0)
        self.video = Video(self.send)
        self.video.on_change = self.profiles.save
        left.addWidget(self.video, 1)
        self.dock = Dock()
        self.dock.hide()
        left.addWidget(self.dock)
        root.addLayout(left, 1)

        self.launcher = Launcher(self)
        self.launcher.launch.connect(self.launch_app)
        self.launcher.pin.connect(self.pin_app)
        self.dock.apps_clicked.connect(lambda: self.launcher.popup_above(self.dock.btn_apps))
        self.dock.action.connect(lambda a: self.send("KEY " + a))
        self.dock.launch.connect(self.launch_app)
        self.dock.unpin.connect(self.unpin_app)
        self.dock.game.connect(self.toggle_game)
        self.dock.landscape.connect(self.toggle_landscape)
        self.dock.panel.connect(lambda: self.side.setVisible(not self.side.isVisible()))
        self.dock.leave.connect(self.leave_pc)

        self.build_side(root)

        QShortcut(QKeySequence("F10"), self, activated=self.toggle_game)
        QShortcut(QKeySequence("F11"), self, activated=self.fullscreen)
        QShortcut(QKeySequence("F12"), self, activated=self.toggle_pc)

        self.load_profile(self.profiles.current)
        self.on_mode_change()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_status)
        self.timer.start(1000)
        self.pad_timer = QTimer(self)
        self.pad_timer.timeout.connect(self.poll_pad)
        self.pad_timer.start(16)

    # ================================================================== interface
    def header(self, text):
        l = QLabel(text)
        l.setObjectName("h")
        return l

    def row(self, layout, items, checkable=False):
        h = QHBoxLayout()
        out = []
        for text, fn in items:
            b = QPushButton(text)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setCheckable(checkable)
            b.clicked.connect(lambda *_, f=fn: f())
            h.addWidget(b)
            out.append(b)
        layout.addLayout(h)
        return out

    def check(self, layout, text, key, default):
        c = QCheckBox(text)
        c.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        c.setChecked(self.cfg.value(key, default, type=bool))
        c.toggled.connect(lambda v: self.cfg.setValue(key, v))
        layout.addWidget(c)
        return c

    def build_side(self, root):
        box = QWidget()
        box.setObjectName("sidebox")
        v = QVBoxLayout(box)
        v.setContentsMargins(16, 16, 16, 16)
        v.setSpacing(8)

        title = QLabel("Celular no PC")
        title.setStyleSheet("font-size:20px; font-weight:700;")
        v.addWidget(title)

        # ---- conexão
        v.addWidget(self.header("CONEXÃO"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["Wi-Fi (digitar o IP)", "USB (cabo, automático)"])
        self.mode_combo.setCurrentIndex(self.cfg.value("mode", 0, type=int))
        self.mode_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mode_combo.currentIndexChanged.connect(self.on_mode_change)
        v.addWidget(self.mode_combo)
        self.ip = QLineEdit(self.cfg.value("ip", ""))
        self.ip.setPlaceholderText("IP do celular, ex: 192.168.0.15")
        self.ip.returnPressed.connect(self.toggle)
        v.addWidget(self.ip)
        self.btn = QPushButton("Conectar")
        self.btn.setObjectName("primary")
        self.btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn.clicked.connect(self.toggle)
        v.addWidget(self.btn)
        self.status = QLabel("Desconectado")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.note = QLabel("")
        self.note.setObjectName("warn")
        self.note.setWordWrap(True)
        v.addWidget(self.note)

        # ---- modo PC
        v.addWidget(self.header("MODO PC (ESTILO DEX)"))
        self.btn_pc = QPushButton("Entrar no Modo PC (F12)")
        self.btn_pc.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_pc.clicked.connect(self.toggle_pc)
        v.addWidget(self.btn_pc)
        self.chk_auto = self.check(v, "Entrar no Modo PC ao conectar", "autopc", True)
        self.chk_land = self.check(v, "Forçar paisagem no Modo PC", "land", True)

        # ---- botões
        v.addWidget(self.header("BOTÕES DO ANDROID"))
        self.row(v, [("◀ Voltar", lambda: self.send("KEY back")), ("● Início", lambda: self.send("KEY home")),
                     ("■ Recentes", lambda: self.send("KEY recents"))])
        self.row(v, [("Notificações", lambda: self.send("KEY notifications")),
                     ("Bloquear", lambda: self.send("KEY lock"))])
        self.row(v, [("Volume −", lambda: self.send("KEY voldown")), ("Volume +", lambda: self.send("KEY volup"))])

        v.addWidget(self.header("AÇÕES"))
        self.row(v, [("Print no celular", lambda: self.send("KEY screenshot"))])
        self.row(v, [("Colar texto do PC", self.paste)])
        self.row(v, [("Salvar imagem da tela", self.save_img)])
        self.row(v, [("Tela cheia (F11)", self.fullscreen)])

        # ---- mapeamento
        v.addWidget(self.header("MAPEAMENTO (TECLADO • MOUSE • CONTROLE)"))
        self.prof_combo = QComboBox()
        self.prof_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fill_profiles()
        self.prof_combo.currentTextChanged.connect(self.on_profile)
        v.addWidget(self.prof_combo)
        self.row(v, [("Novo perfil", self.new_profile), ("Excluir", self.del_profile)])
        (self.btn_edit,) = self.row(v, [("✎ Editar mapeamento", lambda: self.set_mode(
            "normal" if self.video.mode == "edit" else "edit"))], checkable=True)
        self.palette = QWidget()
        pl = QVBoxLayout(self.palette)
        pl.setContentsMargins(0, 0, 0, 0)
        self.row(pl, [("+ Botão", lambda: self.video.start_add("tap")),
                      ("+ Joystick", lambda: self.video.start_add("joy")),
                      ("+ Câmera", lambda: self.video.start_add("cam"))])
        tip = QLabel("Escolha o item, clique no ponto da tela do celular. Arraste para mover, roda do mouse "
                     "muda o tamanho, botão direito abre o menu (trocar tecla, remover).")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        pl.addWidget(tip)
        v.addWidget(self.palette)
        (self.btn_game,) = self.row(v, [("▶ Jogar com mapeamento (F10)", self.toggle_game)], checkable=True)
        self.palette.hide()

        # ---- toque e qualidade
        v.addWidget(self.header("TOQUE"))
        c = self.check(v, "Arrastar em tempo real", "realtime", True)
        c.toggled.connect(lambda x: setattr(self.video, "realtime", x))
        self.video.realtime = c.isChecked()

        v.addWidget(self.header("QUALIDADE"))
        self.qlabel = QLabel("Qualidade da imagem: 60")
        v.addWidget(self.qlabel)
        self.q = QSlider(Qt.Orientation.Horizontal)
        self.q.setRange(20, 95)
        self.q.setValue(60)
        self.q.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.q.valueChanged.connect(lambda x: self.qlabel.setText("Qualidade da imagem: %d" % x))
        self.q.sliderReleased.connect(self.send_cfg)
        v.addWidget(self.q)
        self.fps = QComboBox()
        self.fps.addItems(["10 fps", "15 fps", "20 fps", "30 fps", "45 fps", "60 fps"])
        self.fps.setCurrentIndex(3)
        self.fps.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fps.currentIndexChanged.connect(lambda _: self.send_cfg())
        v.addWidget(self.fps)
        self.scale = QComboBox()
        self.scale.addItems(["Resolução 40%", "Resolução 60%", "Resolução 80%", "Resolução 100%"])
        self.scale.setCurrentIndex(1)
        self.scale.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scale.currentIndexChanged.connect(lambda _: self.send_cfg())
        v.addWidget(self.scale)

        v.addWidget(self.header("COMO USAR"))
        hint = QLabel("Clique = toque • arrastar = deslizar • segurar = toque longo\n"
                      "Botão direito = Voltar • botão do meio = Início • roda = rolar\n"
                      "Teclado digita no campo selecionado (Ctrl+V cola)\n"
                      "Esc = Voltar • Home = Início • End = Recentes\n"
                      "F10 = mapeamento • F11 = tela cheia • F12 = Modo PC\n"
                      "No mapeamento com Câmera, o mouse fica preso na tela: F10 solta.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        v.addStretch(1)

        self.side = QScrollArea()
        self.side.setObjectName("side")
        self.side.setWidgetResizable(True)
        self.side.setFixedWidth(320)
        self.side.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.side.setWidget(box)
        root.addWidget(self.side)

    # ================================================================== conexão
    def send(self, line):
        if self.net:
            self.net.send(line)

    def idle_text(self):
        return "Conectar por USB" if self.mode_combo.currentIndex() == 1 else "Conectar"

    def on_mode_change(self, *_):
        usb = self.mode_combo.currentIndex() == 1
        self.cfg.setValue("mode", self.mode_combo.currentIndex())
        self.ip.setVisible(not usb)
        if not self.net and not self.usbw:
            self.btn.setText(self.idle_text())

    def send_cfg(self):
        fps = int(self.fps.currentText().split()[0])
        scale = int(self.scale.currentText().split()[-1].rstrip("%"))
        self.send("CFG %d %d %d" % (self.q.value(), fps, scale))

    def toggle(self):
        if self.net:
            self.net.close()
            return
        if self.usbw:
            return
        if self.mode_combo.currentIndex() == 1:
            self.usb_mode = True
            self.btn.setText("Preparando USB...")
            self.btn.setEnabled(False)
            self.status.setText("Procurando o celular pelo cabo...")
            self.note.setText("")
            self.usbw = UsbWorker(self.adb)
            self.usbw.done.connect(self.on_usb)
            self.usbw.start()
            return
        ip = self.ip.text().strip()
        if not ip:
            self.status.setText("Digite o IP que aparece no app do celular.")
            return
        self.cfg.setValue("ip", ip)
        self.usb_mode = False
        host, port = ip, PORT
        if ":" in ip:
            host, p = ip.rsplit(":", 1)
            port = int(p) if p.isdigit() else PORT
        self.btn.setText("Cancelar")
        self.status.setText("Conectando...")
        self.note.setText("")
        self.start_net(host, port, 0)

    def on_usb(self, ok, msg, port):
        self.usbw = None
        if not ok:
            self.status.setText(msg)
            self.btn.setText(self.idle_text())
            self.btn.setEnabled(True)
            return
        self.status.setText("No celular, toque em 'Começar agora' para liberar a captura de tela...")
        self.btn.setText("Cancelar")
        self.btn.setEnabled(True)
        self.start_net("127.0.0.1", port, 90)

    def start_net(self, host, port, retry):
        self.last_frames = 0
        self.was_connected = False
        self.net = Net(host, port, retry)
        self.net.tick.connect(self.on_frame)
        self.net.state.connect(self.on_state)
        self.net.apps.connect(self.on_apps)
        self.net.icon.connect(self.on_icon)
        self.net.status.connect(self.on_phone_status)
        self.net.finished.connect(self.on_finished)
        self.net.start()

    def on_state(self, s):
        if s == "connected":
            self.was_connected = True
            self.btn.setText("Desconectar")
            self.btn.setEnabled(True)
            self.send_cfg()
            self.send("APPS")
            self.video.setFocus()
            if self.chk_auto.isChecked():
                self.enter_pc()
        else:
            self.status.setText(s)

    def on_finished(self):
        self.net = None
        if self.usb_mode:
            threading.Thread(target=self.adb.cleanup, daemon=True).start()
        self.btn.setText(self.idle_text())
        self.btn.setEnabled(True)
        if self.was_connected:
            self.status.setText("Desconectado")
        self.was_connected = False
        self.note.setText("")
        self.set_mode("normal")
        if self.pc_mode:
            self.leave_pc(send=False)
        self.video.set_image(None)

    def on_frame(self):
        n = self.net
        if not n:
            return
        img = n.latest
        n.pending = False
        if img is not None:
            self.video.set_image(img)

    def on_phone_status(self, st):
        self.dock.set_status(st)
        notes = []
        if not st.get("acc", True):
            notes.append("Controle (Acessibilidade) está desativado no celular: o PC só vê a tela, não consegue tocar.")
        if st.get("err") == "overlay":
            notes.append("Para forçar paisagem, permita 'sobreposição' no app do celular (passo 3).")
        self.note.setText("\n".join(notes))

    def update_status(self):
        n = self.net
        if n and n.sock and self.video.img is not None:
            fps = n.frames - self.last_frames
            self.last_frames = n.frames
            self.status.setText("Conectado%s • %d fps • %dx%d" % (
                " (USB)" if self.usb_mode else "", fps, self.video.img.width(), self.video.img.height()))

    # ================================================================== Modo PC
    def toggle_pc(self):
        if self.pc_mode:
            self.leave_pc()
        else:
            self.enter_pc()

    def enter_pc(self):
        if self.pc_mode:
            return
        self.pc_mode = True
        self.dock.show()
        self.side.hide()
        self.showMaximized()
        self.btn_pc.setText("Sair do Modo PC (F12)")
        if self.chk_land.isChecked():
            self.landscape_on = True
            self.send("ORI land")
        self.refresh_pins()
        self.video.setFocus()

    def leave_pc(self, send=True):
        if not self.pc_mode:
            return
        self.pc_mode = False
        self.dock.hide()
        self.side.show()
        if self.isFullScreen() or self.isMaximized():
            self.showNormal()
        self.btn_pc.setText("Entrar no Modo PC (F12)")
        if send and self.landscape_on:
            self.send("ORI auto")
        self.landscape_on = False
        self.launcher.hide()

    def toggle_landscape(self):
        self.landscape_on = not self.landscape_on
        self.send("ORI land" if self.landscape_on else "ORI auto")

    def on_apps(self, apps):
        self.names = {a["p"]: a["n"] for a in apps}
        self.launcher.set_apps(apps)
        self.refresh_pins()

    def on_icon(self, pkg, img):
        self.launcher.set_icon(pkg, img)
        if pkg in self.pins:
            self.refresh_pins()

    def refresh_pins(self):
        self.dock.set_pins(self.pins, self.names, self.launcher.icons)

    def pin_app(self, pkg):
        if pkg not in self.pins:
            self.pins.append(pkg)
            self.cfg.setValue("pins", json.dumps(self.pins))
            self.refresh_pins()

    def unpin_app(self, pkg):
        if pkg in self.pins:
            self.pins.remove(pkg)
            self.cfg.setValue("pins", json.dumps(self.pins))
            self.refresh_pins()

    def launch_app(self, pkg):
        if self.usb_mode and self.adb.exe:
            threading.Thread(target=self.adb.launch, args=(pkg,), daemon=True).start()
        else:
            self.send("LAUNCH " + pkg)
        self.video.setFocus()

    # ================================================================== mapeamento
    def fill_profiles(self):
        self.prof_combo.blockSignals(True)
        self.prof_combo.clear()
        self.prof_combo.addItems(list(self.profiles.data))
        self.prof_combo.setCurrentText(self.profiles.current)
        self.prof_combo.blockSignals(False)

    def load_profile(self, name):
        if name in self.profiles.data:
            self.profiles.current = name
            self.profiles.save()
            self.video.mapper.load(self.profiles.data[name])
            self.video.sel = -1
            self.video.update()

    def on_profile(self, name):
        if name:
            self.load_profile(name)

    def new_profile(self):
        name, ok = QInputDialog.getText(self, "Novo perfil", "Nome do perfil (ex: nome do jogo):")
        name = name.strip()
        if ok and name and name not in self.profiles.data:
            self.profiles.data[name] = []
            self.profiles.current = name
            self.fill_profiles()
            self.load_profile(name)

    def del_profile(self):
        name = self.prof_combo.currentText()
        if name in self.profiles.data and QMessageBox.question(
                self, "Excluir perfil", "Excluir o perfil '%s'?" % name) == QMessageBox.StandardButton.Yes:
            del self.profiles.data[name]
            if not self.profiles.data:
                self.profiles.data["Meu perfil"] = []
            self.profiles.current = next(iter(self.profiles.data))
            self.fill_profiles()
            self.load_profile(self.profiles.current)

    def set_mode(self, mode):
        self.btn_edit.setChecked(mode == "edit")
        self.btn_game.setChecked(mode == "game")
        self.palette.setVisible(mode == "edit")
        self.video.set_mode(mode)
        if mode == "game":
            self.video.setFocus()

    def toggle_game(self):
        self.set_mode("normal" if self.video.mode == "game" else "game")

    def poll_pad(self):
        v = self.video
        if self.net is None or v.mode != "game":
            return
        v.mapper.pad_update(self.pad.poll())
        v.mapper.tick()

    # ================================================================== ações
    def paste(self):
        t = QGuiApplication.clipboard().text()
        if t:
            self.send("TXT " + quote(t))

    def save_img(self):
        if self.video.img is None:
            return
        name, _ = QFileDialog.getSaveFileName(self, "Salvar imagem", time.strftime("celular_%Y%m%d_%H%M%S.png"),
                                              "PNG (*.png)")
        if name:
            self.video.img.save(name)

    def fullscreen(self):
        if self.isFullScreen():
            if self.pc_mode:
                self.showMaximized()
            else:
                self.side.show()
                self.showNormal()
        else:
            self.side.hide()
            self.showFullScreen()

    def closeEvent(self, e):
        self.set_mode("normal")
        if self.net:
            self.net.close()
            self.net.wait(1500)
        if self.usb_mode:
            self.adb.cleanup()
        super().closeEvent(e)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    w = Main()
    w.show()
    sys.exit(app.exec())
