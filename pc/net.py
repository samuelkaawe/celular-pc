# -*- coding: utf-8 -*-
"""Conexão com o celular: Wi-Fi/IP, USB (túnel do adb) e a thread que recebe a tela."""
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import time

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from paths import data_dir

PORT = 8765
PKG = "com.celularnopc"
SERVICE = PKG + "/" + PKG + ".ControlAccessibilityService"
NOWIN = 0x08000000 if os.name == "nt" else 0  # não abrir janela preta do adb


class Adb:
    """Usa o adb (já instalado ou o que vai junto com o programa) para ligar o celular pelo cabo."""

    def __init__(self):
        self.exe = self.find()
        self.serial = None
        self.port = None

    def find(self):
        p = shutil.which("adb")
        if p:
            return p
        src = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "platform-tools")
        dst = os.path.join(data_dir(), "platform-tools")
        exe = os.path.join(dst, "adb.exe")
        if not os.path.exists(exe) and os.path.isdir(src):
            try:  # copia para uma pasta fixa, assim o adb não trava a pasta temporária do programa
                shutil.copytree(src, dst, dirs_exist_ok=True)
            except OSError:
                pass
        return exe if os.path.exists(exe) else None

    def run(self, *args, timeout=20, serial=True):
        if not self.exe:
            return -1, "adb não encontrado"
        cmd = [self.exe] + (["-s", self.serial] if serial and self.serial else []) + list(args)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=timeout, creationflags=NOWIN)
            return r.returncode, (r.stdout + r.stderr).strip()
        except (OSError, subprocess.SubprocessError) as e:
            return -1, str(e)

    def devices(self):
        rc, out = self.run("devices", serial=False, timeout=30)
        res, seen = [], False
        for line in out.splitlines():
            if line.startswith("List of devices"):
                seen = True
                continue
            parts = line.split()
            if seen and len(parts) >= 2:
                res.append((parts[0], parts[1]))
        return res

    def setup(self):
        """Prepara tudo pelo cabo. Devolve (ok, mensagem, porta local do túnel)."""
        if not self.exe:
            return False, "adb não encontrado. Instale o platform-tools do Android ou use a versão completa do programa.", None
        devs = self.devices()
        ready = [d for d in devs if d[1] == "device"]
        if not ready:
            if any(d[1] == "unauthorized" for d in devs):
                return False, "Celular conectado, mas não autorizado: toque em 'Permitir' na tela do celular (Depuração USB) e tente de novo.", None
            return False, "Nenhum celular encontrado. Conecte o cabo USB e ative a Depuração USB em Opções do desenvolvedor.", None
        self.serial = ready[0][0]
        rc, out = self.run("shell", "pm", "path", PKG)
        if "package:" not in out:
            return False, "O app Celular no PC não está instalado no celular. Instale o APK primeiro.", None
        rc, out = self.run("forward", "tcp:0", "tcp:%d" % PORT)
        port = out.strip().splitlines()[-1].strip() if out.strip() else ""
        if rc != 0 or not port.isdigit():
            return False, "Falha ao criar o túnel USB: " + out, None
        self.port = int(port)
        # liga a Acessibilidade sem passar pela tela de configurações (também evita o bloqueio de "configurações restritas")
        rc, cur = self.run("shell", "settings", "get", "secure", "enabled_accessibility_services")
        cur = cur.strip()
        if SERVICE not in cur:
            new = SERVICE if cur in ("", "null") else cur + ":" + SERVICE
            self.run("shell", "settings", "put", "secure", "enabled_accessibility_services", new)
        self.run("shell", "settings", "put", "secure", "accessibility_enabled", "1")
        self.run("shell", "appops", "set", PKG, "SYSTEM_ALERT_WINDOW", "allow")
        self.run("shell", "pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS")
        # abre o app já pedindo a captura de tela (o celular mostra "Começar agora")
        self.run("shell", "am", "start", "-n", PKG + "/.MainActivity", "--ez", "autostart", "true")
        return True, "ok", self.port

    def launch(self, pkg):
        self.run("shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1")

    def cleanup(self):
        if self.port:
            self.run("forward", "--remove", "tcp:%d" % self.port)
            self.port = None


class UsbWorker(QThread):
    done = Signal(bool, str, int)

    def __init__(self, adb):
        super().__init__()
        self.adb = adb

    def run(self):
        ok, msg, port = self.adb.setup()
        self.done.emit(ok, msg, port or 0)


class Net(QThread):
    """Recebe quadros/apps/status do celular e envia comandos."""
    tick = Signal()
    state = Signal(str)
    apps = Signal(object)
    icon = Signal(str, object)
    status = Signal(object)

    def __init__(self, host, port, retry=0):
        super().__init__()
        self.host = host
        self.port = port
        self.retry = retry        # segundos tentando de novo (USB: espera você aceitar no celular)
        self.sock = None
        self.latest = None
        self.pending = False
        self.frames = 0
        self.stop_flag = False

    def send(self, line):
        s = self.sock
        if not s:
            return
        try:
            s.sendall((line + "\n").encode("utf-8"))
        except OSError:
            pass

    def close(self):
        self.stop_flag = True
        try:
            if self.sock:
                self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def recv_exact(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError()
            buf += chunk
        return bytes(buf)

    def _connect(self):
        deadline = time.time() + self.retry
        while not self.stop_flag:
            try:
                s = socket.create_connection((self.host, self.port), timeout=5)
                s.settimeout(2.0)
                try:
                    alive = bool(s.recv(5, socket.MSG_PEEK))
                except socket.timeout:
                    alive = self.retry == 0   # Wi-Fi: o celular está lá, só não mandou quadro ainda
                except OSError:
                    alive = False
                if alive:
                    s.settimeout(None)
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    return s
                s.close()
            except OSError:
                pass
            if time.time() >= deadline:
                break
            time.sleep(1.0)
        return None

    def run(self):
        s = self._connect()
        if s is None:
            if not self.stop_flag:
                self.state.emit("Não conectou. Confira se a transmissão está ligada no celular "
                                "(e, no Wi-Fi, se o IP está certo e os dois estão na mesma rede).")
            return
        self.sock = s
        self.state.emit("connected")
        try:
            while not self.stop_flag:
                t, n = struct.unpack(">BI", self.recv_exact(5))
                if n > 30_000_000:
                    break
                d = self.recv_exact(n)
                if t == 1:
                    img = QImage()
                    if img.loadFromData(d):
                        self.latest = img
                        self.frames += 1
                        if not self.pending:
                            self.pending = True
                            self.tick.emit()
                elif t == 3:
                    self.apps.emit(json.loads(d.decode("utf-8")))
                elif t == 4:
                    i = d.index(b"\0")
                    img = QImage()
                    if img.loadFromData(d[i + 1:]):
                        self.icon.emit(d[:i].decode("utf-8"), img)
                elif t == 5:
                    self.status.emit(json.loads(d.decode("utf-8")))
        except (OSError, ConnectionError, struct.error, ValueError):
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        self.sock = None
