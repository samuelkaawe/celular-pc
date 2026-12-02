# -*- coding: utf-8 -*-
"""Mapeamento: transforma teclado, mouse e controle do PC em toques no celular.

Elementos de um perfil (todos com coordenadas normalizadas 0..1 da tela do celular):
  {"t": "tap", "k": "Space", "x": .., "y": .., "a": ""}      tecla/botão -> toque (ou ação do Android em "a")
  {"t": "joy", "k": ["W","A","S","D"], "x": .., "y": .., "r": 0.08}   joystick virtual (teclas + analógico esquerdo)
  {"t": "cam", "x": .., "y": .., "r": 0.16, "s": 1.0}        câmera (movimento do mouse + analógico direito)

Nomes de entrada: teclas ("W", "Space", "Shift"...), "Mouse1".."Mouse5", "WheelUp"/"WheelDown",
botões do controle "PAD_A", "PAD_LB", "PAD_RT"...
"""
import ctypes
import json
import math
import os
import time

from paths import data_dir

TAP_R = 0.028  # raio visual de um botão (fração da largura)


def new_tap(key, x, y, action=""):
    return {"t": "tap", "k": key, "x": x, "y": y, "a": action}


def new_joy(x, y, r=0.08, keys=None):
    return {"t": "joy", "k": list(keys or ["W", "A", "S", "D"]), "x": x, "y": y, "r": r}


def new_cam(x, y, r=0.16, s=1.0):
    return {"t": "cam", "x": x, "y": y, "r": r, "s": s}


def preset_fps():
    return [
        new_joy(0.14, 0.66),
        new_cam(0.72, 0.45),
        new_tap("Mouse1", 0.86, 0.60),
        new_tap("Space", 0.92, 0.72),
        new_tap("R", 0.64, 0.85),
        new_tap("E", 0.74, 0.88),
        new_tap("C", 0.93, 0.88),
        new_tap("Shift", 0.22, 0.88),
        new_tap("Escape", 0.50, 0.06, "back"),
        new_tap("PAD_A", 0.92, 0.72),
        new_tap("PAD_RT", 0.86, 0.60),
        new_tap("PAD_X", 0.64, 0.85),
        new_tap("PAD_Y", 0.74, 0.88),
        new_tap("PAD_B", 0.93, 0.88),
        new_tap("PAD_START", 0.50, 0.06, "back"),
    ]


# ---------------------------------------------------------------- controle (XInput)
class _Gamepad(ctypes.Structure):
    _fields_ = [("wButtons", ctypes.c_ushort), ("bLeftTrigger", ctypes.c_ubyte),
                ("bRightTrigger", ctypes.c_ubyte), ("sThumbLX", ctypes.c_short),
                ("sThumbLY", ctypes.c_short), ("sThumbRX", ctypes.c_short),
                ("sThumbRY", ctypes.c_short)]


class _State(ctypes.Structure):
    _fields_ = [("dwPacketNumber", ctypes.c_uint32), ("Gamepad", _Gamepad)]


class Pad:
    """Lê controles de Xbox/XInput (Windows). poll() devolve (botões, lx, ly, rx, ry) ou None."""
    BTN = {0x0001: "PAD_UP", 0x0002: "PAD_DOWN", 0x0004: "PAD_LEFT", 0x0008: "PAD_RIGHT",
           0x0010: "PAD_START", 0x0020: "PAD_BACK", 0x0040: "PAD_L3", 0x0080: "PAD_R3",
           0x0100: "PAD_LB", 0x0200: "PAD_RB", 0x1000: "PAD_A", 0x2000: "PAD_B",
           0x4000: "PAD_X", 0x8000: "PAD_Y"}

    def __init__(self):
        self.dll = None
        self.idx = None
        self.next_scan = 0.0
        if os.name == "nt":
            for n in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
                try:
                    self.dll = ctypes.WinDLL(n)
                    break
                except OSError:
                    pass

    def _get(self, i):
        st = _State()
        if self.dll.XInputGetState(i, ctypes.byref(st)) == 0:
            return st
        return None

    def poll(self):
        if not self.dll:
            return None
        st = None
        if self.idx is not None:
            st = self._get(self.idx)
            if st is None:
                self.idx = None
        if st is None:
            now = time.time()
            if now < self.next_scan:
                return None
            self.next_scan = now + 1.5
            for i in range(4):
                st = self._get(i)
                if st is not None:
                    self.idx = i
                    break
        if st is None:
            return None
        g = st.Gamepad
        btn = {name for m, name in self.BTN.items() if g.wButtons & m}
        if g.bLeftTrigger > 40:
            btn.add("PAD_LT")
        if g.bRightTrigger > 40:
            btn.add("PAD_RT")

        def n(v):
            return max(-1.0, v / 32767.0)

        return btn, n(g.sThumbLX), n(g.sThumbLY), n(g.sThumbRX), n(g.sThumbRY)


# ---------------------------------------------------------------- motor do mapeamento
class Mapper:
    """Recebe eventos de entrada e manda DN/MV/UP/KEY para o celular via send(linha)."""

    def __init__(self, send, aspect=lambda: 1.0, width=lambda: 800.0):
        self.send = send
        self.aspect = aspect   # largura/altura da imagem do celular na tela
        self.width = width     # largura da imagem na tela do PC (pixels)
        self.elements = []
        self.st = []
        self.taps = {}
        self.joys = {}
        self.last_id = 0
        self.used = set()
        self.pad_btns = set()
        self.last_pad = time.time()
        self.rebuild()

    # -- configuração
    def load(self, elements):
        self.release_all()
        self.elements = elements
        self.rebuild()

    def rebuild(self):
        self.release_all()
        self.st = [dict() for _ in self.elements]
        self.taps = {}
        self.joys = {}
        for i, e in enumerate(self.elements):
            if e["t"] == "tap" and e.get("k"):
                self.taps.setdefault(e["k"], []).append(i)
            elif e["t"] == "joy":
                for d, k in zip(("u", "l", "d", "r"), e.get("k", [])):
                    if k:
                        self.joys.setdefault(k, []).append((i, d))

    @property
    def has_cam(self):
        return any(e["t"] == "cam" for e in self.elements)

    def handles(self, name):
        return name in self.taps or name in self.joys

    # -- ids de "dedos" (1..9, em rodízio para não reutilizar logo)
    def alloc(self):
        for _ in range(9):
            self.last_id = self.last_id % 9 + 1
            if self.last_id not in self.used:
                self.used.add(self.last_id)
                return self.last_id
        return None

    def put(self, pid):
        self.used.discard(pid)

    # -- teclas / botões
    def key_down(self, name):
        for i in self.taps.get(name, []):
            self.tap_down(i)
        for i, d in self.joys.get(name, []):
            self.st[i].setdefault("keys", set()).add(d)
            self.joy_update(i)

    def key_up(self, name):
        for i in self.taps.get(name, []):
            self.tap_up(i)
        for i, d in self.joys.get(name, []):
            self.st[i].setdefault("keys", set()).discard(d)
            self.joy_update(i)

    def tap_down(self, i):
        e, s = self.elements[i], self.st[i]
        if e.get("a"):
            self.send("KEY " + e["a"])
            return
        if "pid" in s:
            return
        pid = self.alloc()
        if pid is None:
            return
        s["pid"] = pid
        self.send("DN %d %.4f %.4f" % (pid, e["x"], e["y"]))

    def tap_up(self, i):
        s = self.st[i]
        pid = s.pop("pid", None)
        if pid is not None:
            self.send("UP %d" % pid)
            self.put(pid)

    # -- joystick
    def joy_update(self, i):
        e, s = self.elements[i], self.st[i]
        k = s.get("keys", set())
        vx = (1 if "r" in k else 0) - (1 if "l" in k else 0) + s.get("px", 0.0)
        vy = (1 if "d" in k else 0) - (1 if "u" in k else 0) + s.get("py", 0.0)
        m = math.hypot(vx, vy)
        if m > 1.0:
            vx, vy, m = vx / m, vy / m, 1.0
        pid = s.get("pid")
        if m > 0.05:
            x = min(max(e["x"] + vx * e["r"], 0.0), 1.0)
            y = min(max(e["y"] + vy * e["r"] * self.aspect(), 0.0), 1.0)
            if pid is None:
                pid = self.alloc()
                if pid is None:
                    return
                s["pid"] = pid
                self.send("DN %d %.4f %.4f" % (pid, e["x"], e["y"]))
            self.send("MV %d %.4f %.4f" % (pid, x, y))
        elif pid is not None:
            self.send("UP %d" % pid)
            self.put(pid)
            s.pop("pid", None)

    # -- câmera
    def cam_move(self, i, dxw, dyw):
        """dxw/dyw: deslocamento em frações da LARGURA da tela do celular."""
        e, s = self.elements[i], self.st[i]
        pid = s.get("pid")
        if pid is None:
            pid = self.alloc()
            if pid is None:
                return
            s["pid"] = pid
            s["off"] = [0.0, 0.0]
            s["sent"] = 0.0
            self.send("DN %d %.4f %.4f" % (pid, e["x"], e["y"]))
        off = s["off"]
        off[0] += dxw
        off[1] += dyw
        if math.hypot(off[0], off[1]) > e["r"]:
            # chegou na borda da área: solta; o próximo movimento toca de novo no centro
            self.send("UP %d" % pid)
            self.put(pid)
            s.pop("pid", None)
            s.pop("off", None)
            return
        s["t"] = time.time()
        s["pend"] = True
        self.flush_cam(i)

    def flush_cam(self, i, force=False):
        e, s = self.elements[i], self.st[i]
        pid = s.get("pid")
        now = time.time()
        if pid is None or not s.get("pend"):
            return
        if not force and now - s.get("sent", 0.0) < 0.012:
            return
        off = s["off"]
        x = min(max(e["x"] + off[0], 0.0), 1.0)
        y = min(max(e["y"] + off[1] * self.aspect(), 0.0), 1.0)
        self.send("MV %d %.4f %.4f" % (pid, x, y))
        s["sent"] = now
        s["pend"] = False

    def mouse_delta(self, dx, dy):
        w = max(self.width(), 1.0)
        for i, e in enumerate(self.elements):
            if e["t"] == "cam":
                k = 1.6 * e.get("s", 1.0) / w
                self.cam_move(i, dx * k, dy * k)

    def tick(self):
        """Chamar ~60x por segundo: envia movimentos pendentes e solta a câmera parada."""
        now = time.time()
        for i, e in enumerate(self.elements):
            if e["t"] != "cam":
                continue
            s = self.st[i]
            if s.get("pid") is None:
                continue
            if now - s.get("t", now) > 0.12:
                self.send("UP %d" % s["pid"])
                self.put(s["pid"])
                s.pop("pid", None)
                s.pop("off", None)
            else:
                self.flush_cam(i)

    # -- controle
    @staticmethod
    def dead(x, y, dz=0.22):
        m = math.hypot(x, y)
        if m < dz:
            return 0.0, 0.0
        k = (min(m, 1.0) - dz) / (1.0 - dz) / m
        return x * k, y * k

    def pad_update(self, state):
        now = time.time()
        dt = min(now - self.last_pad, 0.1)
        self.last_pad = now
        if state is None:
            btns, lx, ly, rx, ry = set(), 0.0, 0.0, 0.0, 0.0
        else:
            btns, lx, ly, rx, ry = state
        for n in btns - self.pad_btns:
            self.key_down(n)
        for n in self.pad_btns - btns:
            self.key_up(n)
        self.pad_btns = set(btns)
        lx, ly = self.dead(lx, ly)
        rx, ry = self.dead(rx, ry)
        for i, e in enumerate(self.elements):
            s = self.st[i]
            if e["t"] == "joy":
                if s.get("px", 0.0) != lx or s.get("py", 0.0) != -ly:
                    s["px"], s["py"] = lx, -ly
                    self.joy_update(i)
            elif e["t"] == "cam" and (rx or ry):
                k = 0.9 * e.get("s", 1.0) * dt
                self.cam_move(i, rx * k, -ry * k)

    # -- parar tudo
    def release_all(self):
        for s in self.st:
            pid = s.get("pid")
            if pid is not None:
                self.send("UP %d" % pid)
        self.st = [dict() for _ in self.elements]
        self.used = set()
        self.pad_btns = set()


# ---------------------------------------------------------------- perfis salvos
class Profiles:
    def __init__(self):
        self.path = os.path.join(data_dir(), "perfis.json")
        self.data = {}
        self.current = ""
        try:
            with open(self.path, encoding="utf-8") as f:
                j = json.load(f)
            self.data = j.get("profiles", {})
            self.current = j.get("current", "")
        except (OSError, ValueError):
            pass
        if not self.data:
            self.data = {"Modelo FPS (edite as posições)": preset_fps(), "Meu perfil": []}
        if self.current not in self.data:
            self.current = next(iter(self.data))

    def save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({"profiles": self.data, "current": self.current}, f, ensure_ascii=False, indent=1)
        except OSError:
            pass
