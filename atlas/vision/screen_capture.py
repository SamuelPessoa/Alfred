"""Captura a tela atual e devolve o caminho da imagem salva."""
from __future__ import annotations

import os
import time

import uuid


def capture_screen(save_dir: str, max_width: int = 1600, monitor_index: int = 0) -> str:
    """Captura o monitor indicado (0 = todos os monitores juntos, 1 = primeiro
    monitor físico, etc.), redimensiona para no máximo max_width de largura
    (economiza tokens/latência ao mandar pro modelo) e salva em PNG."""
    import mss
    from PIL import Image
    os.makedirs(save_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out_path = os.path.join(save_dir, f"screen_{ts}_{uuid.uuid4().hex[:8]}.png")

    with mss.mss() as sct:
        monitor = sct.monitors[monitor_index]
        shot = sct.grab(monitor)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    if img.width > max_width:
        ratio = max_width / img.width
        img = img.resize((max_width, int(img.height * ratio)))

    img.save(out_path)
    return out_path
