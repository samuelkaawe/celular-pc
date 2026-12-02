# -*- coding: utf-8 -*-
import os


def data_dir():
    """Pasta onde o programa guarda perfis de mapeamento e o adb."""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "CelularNoPC")
    os.makedirs(d, exist_ok=True)
    return d
