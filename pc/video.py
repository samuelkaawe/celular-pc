# -*- coding: utf-8 -*-
"""Tela do celular no PC: espelha, converte mouse/teclado em toques, roda o mapeamento e edita o mapeamento."""
import time
from urllib.parse import quote

from PySide6.QtCore import Qt, QPointF, QRectF, QPoint, QTimer
from PySide6.QtGui import QPainter, QColor, QPen, QCursor, QFont
from PySide6.QtWidgets import QWidget, QMenu

from mapper import Mapper, new_tap, new_joy, new_cam, TAP_R
from widgets import KeyCapture, key_name, MOUSE_NAMES

COLORS = {"tap": (59, 130, 246), "joy": (52, 199, 89), "cam": (255, 159, 10)}
ACTIONS = [("Nenhuma (toca na tela)", ""), ("Voltar", "back"), ("Início", "home"), ("Recentes", "recents"),
           ("Notificações", "notifications"), ("Volume +", "volup"), ("Volume −", "voldown"),
           ("Print no celular", "screenshot")]
ACTION_LABEL = {code: label for label, code in ACTIONS if code}


class Video(QWidget):
    def __init__(self, send):
        super().__init__()
        self.send = send
        self.img = None
        self.rect_img = QRectF()
        self.mapper = Mapper(send, self.aspect, self.img_w)
        self.mode = "normal"        # normal | game | edit
        self.realtime = True        # arrastar em tempo real (senão, o deslize vai ao soltar)
        self.pending_add = None
        self.sel = -1
        self.drag = False
        self.on_change = lambda: None
        self.down = False
        self.rt = False
        self.path = []
        self.t0 = 0.0
        self.last_mv = 0.0
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 240)

    # ------------------------------------------------------------ geometria
    def aspect(self):
        r = self.rect_img
        return r.width() / r.height() if r.height() > 0 else 1.0

    def img_w(self):
        return self.rect_img.width() or 800.0

    def set_image(self, img):
        self.img = img
        self.update()

    def norm(self, pos):
        r = self.rect_img
        if r.width() <= 0 or r.height() <= 0:
            return None
        x = min(max((pos.x() - r.left()) / r.width(), 0.0), 1.0)
        y = min(max((pos.y() - r.top()) / r.height(), 0.0), 1.0)
        return (x, y)

    def px(self, x, y):
        r = self.rect_img
        return QPointF(r.left() + x * r.width(), r.top() + y * r.height())

    def center_global(self):
        return self.mapToGlobal(QPoint(self.width() // 2, self.height() // 2))

    # ------------------------------------------------------------ modos
    def set_mode(self, mode):
        if self.mode == "game":
            self.mapper.release_all()
            self.send("UPALL")
        self.mode = mode
        self.sel = -1
        self.drag = False
        self.pending_add = None
        self.unsetCursor()
        if mode == "game":
            self.mapper.rebuild()
            self.setFocus()
            if self.mapper.has_cam:
                self.setCursor(Qt.CursorShape.BlankCursor)
                QCursor.setPos(self.center_global())
        self.update()

    def start_add(self, kind):
        self.pending_add = kind
        self.setCursor(Qt.CursorShape.CrossCursor)

    # ------------------------------------------------------------ desenho
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#0B0E12"))
        if self.img is None:
            p.setPen(QColor("#6B7785"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Conecte ao celular para ver a tela aqui")
            return
        iw, ih = self.img.width(), self.img.height()
        s = min(self.width() / iw, self.height() / ih)
        w, h = iw * s, ih * s
        self.rect_img = QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(self.rect_img, self.img)
        if self.mode == "edit":
            self.draw_elements(p, 90)
        elif self.mode == "game":
            self.draw_elements(p, 25)
        if self.down and not self.rt and len(self.path) > 1:
            p.setPen(QPen(QColor(80, 160, 255, 200), 4))
            pts = [self.px(x, y) for x, y in self.path]
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)

    def label(self, e):
        if e["t"] == "tap":
            k = e["k"].replace("PAD_", "🎮")
            return k + ("→" + ACTION_LABEL.get(e["a"], e["a"]) if e.get("a") else "")
        if e["t"] == "joy":
            return "".join(x[:1] for x in e["k"]) if all(len(x) == 1 for x in e["k"]) else "Joystick"
        return "Câmera"

    def draw_elements(self, p, alpha):
        w = self.rect_img.width()
        for i, e in enumerate(self.mapper.elements):
            c = self.px(e["x"], e["y"])
            rad = (TAP_R if e["t"] == "tap" else e["r"]) * w
            rad = max(rad, 12)
            r, g, b = COLORS[e["t"]]
            sel = i == self.sel and self.mode == "edit"
            p.setPen(QPen(QColor(255, 255, 255, 230) if sel else QColor(r, g, b, 230), 3 if sel else 2))
            p.setBrush(QColor(r, g, b, alpha))
            p.drawEllipse(c, rad, rad)
            p.setPen(QColor(255, 255, 255, 235 if alpha > 50 else 120))
            f = QFont(p.font())
            f.setPointSize(9 if e["t"] == "tap" else 11)
            f.setBold(True)
            p.setFont(f)
            p.drawText(QRectF(c.x() - rad, c.y() - rad, 2 * rad, 2 * rad), Qt.AlignmentFlag.AlignCenter,
                       self.label(e))

    # ------------------------------------------------------------ edição
    def hit(self, n):
        r = self.rect_img
        els = self.mapper.elements
        for i in range(len(els) - 1, -1, -1):
            e = els[i]
            rad = (TAP_R if e["t"] == "tap" else e["r"]) * r.width()
            dx = (n[0] - e["x"]) * r.width()
            dy = (n[1] - e["y"]) * r.height()
            if (dx * dx + dy * dy) ** 0.5 <= max(rad, 14):
                return i
        return -1

    def add_element(self, kind, x, y):
        els = self.mapper.elements
        if kind == "tap":
            dlg = KeyCapture(self.window(), "Aperte o que vai tocar neste ponto da tela")
            dlg.exec()
            if not dlg.result_name:
                return
            els.append(new_tap(dlg.result_name, x, y))
        elif kind == "joy":
            els.append(new_joy(x, y))
        else:
            els.append(new_cam(x, y))
        self.sel = len(els) - 1
        self.mapper.rebuild()
        self.on_change()
        self.update()

    def remove(self, i):
        if 0 <= i < len(self.mapper.elements):
            del self.mapper.elements[i]
            self.sel = -1
            self.mapper.rebuild()
            self.on_change()
            self.update()

    def rebind(self, i):
        dlg = KeyCapture(self.window(), "Aperte a nova tecla / botão")
        dlg.exec()
        if dlg.result_name:
            self.mapper.elements[i]["k"] = dlg.result_name
            self.mapper.rebuild()
            self.on_change()
            self.update()

    def rejoy(self, i):
        keys = []
        for nome in ("CIMA", "ESQUERDA", "BAIXO", "DIREITA"):
            dlg = KeyCapture(self.window(), "Tecla para andar para " + nome)
            dlg.exec()
            if not dlg.result_name:
                return
            keys.append(dlg.result_name)
        self.mapper.elements[i]["k"] = keys
        self.mapper.rebuild()
        self.on_change()
        self.update()

    def set_action(self, i, code):
        self.mapper.elements[i]["a"] = code
        self.mapper.rebuild()
        self.on_change()
        self.update()

    def sens(self, i, delta):
        e = self.mapper.elements[i]
        e["s"] = round(min(max(e.get("s", 1.0) + delta, 0.2), 5.0), 2)
        self.on_change()

    def menu(self, i, pos):
        e = self.mapper.elements[i]
        m = QMenu(self)
        acts = []
        if e["t"] == "tap":
            acts.append((m.addAction("Mudar tecla / botão"), lambda: self.rebind(i)))
            sub = m.addMenu("Ação do Android")
            for label, code in ACTIONS:
                acts.append((sub.addAction(label), lambda code=code: self.set_action(i, code)))
        elif e["t"] == "joy":
            acts.append((m.addAction("Redefinir teclas (cima, esquerda, baixo, direita)"), lambda: self.rejoy(i)))
        else:
            acts.append((m.addAction("Sensibilidade + (agora %.1f)" % e.get("s", 1.0)), lambda: self.sens(i, 0.2)))
            acts.append((m.addAction("Sensibilidade −"), lambda: self.sens(i, -0.2)))
        m.addSeparator()
        acts.append((m.addAction("Remover"), lambda: self.remove(i)))
        chosen = m.exec(pos)
        for a, fn in acts:
            if a is chosen:
                fn()
                break

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, e):
        self.setFocus()
        n = self.norm(e.position())
        if self.img is None or n is None:
            return
        if self.mode == "edit":
            if e.button() == Qt.MouseButton.RightButton:
                i = self.hit(n)
                if i >= 0:
                    self.sel = i
                    self.update()
                    self.menu(i, e.globalPosition().toPoint())
                return
            if e.button() != Qt.MouseButton.LeftButton:
                return
            if self.pending_add:
                kind, self.pending_add = self.pending_add, None
                self.unsetCursor()
                self.add_element(kind, n[0], n[1])
                return
            self.sel = self.hit(n)
            self.drag = self.sel >= 0
            self.update()
            return
        if self.mode == "game":
            name = MOUSE_NAMES.get(e.button())
            if name and self.mapper.handles(name):
                self.mapper.key_down(name)
                return
            if self.mapper.has_cam:
                return
        b = e.button()
        if b == Qt.MouseButton.LeftButton:
            self.down = True
            self.rt = self.realtime
            self.t0 = time.time()
            self.path = [n]
            if self.rt:
                self.send("DN 0 %.4f %.4f" % n)
        elif b == Qt.MouseButton.RightButton:
            self.send("KEY back")
        elif b == Qt.MouseButton.MiddleButton:
            self.send("KEY home")

    def mouseMoveEvent(self, e):
        if self.mode == "game" and self.mapper.has_cam:
            if not self.hasFocus():
                return
            c = self.center_global()
            g = e.globalPosition().toPoint()
            dx, dy = g.x() - c.x(), g.y() - c.y()
            if dx or dy:
                self.mapper.mouse_delta(dx, dy)
                QCursor.setPos(c)
            return
        if self.mode == "edit":
            if self.drag and 0 <= self.sel < len(self.mapper.elements):
                n = self.norm(e.position())
                if n:
                    el = self.mapper.elements[self.sel]
                    el["x"], el["y"] = n
                    self.update()
            return
        if not self.down:
            return
        n = self.norm(e.position())
        if n is None:
            return
        lx, ly = self.path[-1]
        if abs(n[0] - lx) + abs(n[1] - ly) > 0.003:
            self.path.append(n)
            if self.rt:
                now = time.time()
                if now - self.last_mv >= 0.015:
                    self.last_mv = now
                    self.send("MV 0 %.4f %.4f" % n)
            else:
                self.update()

    def mouseReleaseEvent(self, e):
        if self.mode == "edit":
            if self.drag:
                self.drag = False
                self.on_change()
            return
        if self.mode == "game":
            name = MOUSE_NAMES.get(e.button())
            if name and self.mapper.handles(name):
                self.mapper.key_up(name)
                return
        if e.button() != Qt.MouseButton.LeftButton or not self.down:
            return
        self.down = False
        path = self.path
        if self.rt:
            x, y = path[-1]
            self.send("MV 0 %.4f %.4f" % (x, y))
            self.send("UP 0")
            return
        self.update()
        dur = int((time.time() - self.t0) * 1000)
        x0, y0 = path[0]
        moved = max(abs(x - x0) + abs(y - y0) for x, y in path)
        if moved < 0.02:
            if dur < 350:
                self.send("TAP %.4f %.4f" % (x0, y0))
            else:
                self.send("GES %d %.4f %.4f" % (min(dur, 3000), x0, y0))
        else:
            if len(path) > 40:
                step = len(path) / 40.0
                path = [path[int(i * step)] for i in range(40)] + [path[-1]]
            pts = " ".join("%.4f %.4f" % pt for pt in path)
            self.send("GES %d %s" % (max(80, min(dur, 2500)), pts))

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        dx = e.angleDelta().x()
        if self.mode == "edit":
            if 0 <= self.sel < len(self.mapper.elements) and dy:
                el = self.mapper.elements[self.sel]
                if el["t"] != "tap":
                    el["r"] = round(min(max(el["r"] + (0.005 if dy > 0 else -0.005), 0.03), 0.4), 3)
                    self.on_change()
                    self.update()
            return
        if self.mode == "game":
            name = "WheelUp" if dy > 0 else "WheelDown"
            if dy and self.mapper.handles(name):
                self.mapper.key_down(name)
                QTimer.singleShot(40, lambda: self.mapper.key_up(name))
                return
            if self.mapper.has_cam:
                return
        n = self.norm(e.position())
        if n is None or self.img is None:
            return
        x, y = n
        clamp = lambda v: min(max(v, 0.03), 0.97)
        if dy:
            d = min(0.5, 0.18 * abs(dy) / 120.0)
            a, b = (y - d / 2, y + d / 2) if dy > 0 else (y + d / 2, y - d / 2)
            self.send("GES 220 %.4f %.4f %.4f %.4f" % (x, clamp(a), x, clamp(b)))
        elif dx:
            d = min(0.5, 0.18 * abs(dx) / 120.0)
            a, b = (x - d / 2, x + d / 2) if dx > 0 else (x + d / 2, x - d / 2)
            self.send("GES 220 %.4f %.4f %.4f %.4f" % (clamp(a), y, clamp(b), y))

    def focusOutEvent(self, e):
        if self.mode == "game":
            self.mapper.release_all()
            self.send("UPALL")
        super().focusOutEvent(e)

    # ------------------------------------------------------------ teclado
    def scroll(self, direction):
        a, b = (0.35, 0.65) if direction < 0 else (0.65, 0.35)
        self.send("GES 250 0.5000 %.4f 0.5000 %.4f" % (a, b))

    def keyPressEvent(self, e):
        k = e.key()
        K = Qt.Key
        if self.mode == "game":
            if not e.isAutoRepeat():
                self.mapper.key_down(key_name(k))
            return
        if self.mode == "edit":
            if k in (K.Key_Delete, K.Key_Backspace) and self.sel >= 0:
                self.remove(self.sel)
            return
        ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if k == K.Key_Escape:
            self.send("KEY back")
        elif k == K.Key_Home:
            self.send("KEY home")
        elif k == K.Key_End:
            self.send("KEY recents")
        elif k == K.Key_Backspace:
            self.send("KEY backspace")
        elif k in (K.Key_Return, K.Key_Enter):
            self.send("KEY enter")
        elif k in (K.Key_Up, K.Key_PageUp):
            self.scroll(-1)
        elif k in (K.Key_Down, K.Key_PageDown):
            self.scroll(+1)
        elif k == K.Key_V and ctrl:
            t = self.clipboard_text()
            if t:
                self.send("TXT " + quote(t))
        elif not ctrl and e.text() and e.text().isprintable():
            self.send("TXT " + quote(e.text()))
        else:
            e.ignore()

    def keyReleaseEvent(self, e):
        if self.mode == "game" and not e.isAutoRepeat():
            self.mapper.key_up(key_name(e.key()))

    @staticmethod
    def clipboard_text():
        from PySide6.QtGui import QGuiApplication
        return QGuiApplication.clipboard().text()
