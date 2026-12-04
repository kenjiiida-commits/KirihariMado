"""かざり窓（サムネイル作りの自作ソフト）へ渡す：今の場面の絵・立ち絵・文字を .kazari にして開く"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time

from PySide6.QtGui import QImage, QImageReader

KAZARI_DIR = os.path.join(os.path.expanduser("~"), ".local", "share", "kirihari-mado", "kazari")
KAZARI_URL = "https://github.com/kenjiiida-commits/KazariMado/releases"
CW, CH = 1280, 720          # かざり窓のキャンバス


def kazari_exe():
    return shutil.which("kazari-mado")


def frame_image(proj, t, out_png):
    """タイムラインの t 秒の映像の絵（テロップや立ち絵は入れない）を PNG にする"""
    from .auto import last_frame
    acc = 0.0
    for c in proj.clips:
        if t < acc + c.length or c is proj.clips[-1]:
            local = min(max(0.0, t - acc), c.length - 0.05)
            if c.kind == "image":
                img = QImage(c.path)
                return out_png if not img.isNull() and img.save(out_png) else None
            src = c.in_s + local * (c.speed if c.kind == "video" else 1.0)
            return out_png if last_frame(c.path, src, out_png) else None
        acc += c.length
    return None


def text_item(text):
    lines = [x for x in text.split("\n") if x.strip()] or [" "]
    longest = max(len(x) for x in lines)
    size = int(min(120, max(60, 1150 / max(1, longest))))
    n = len(lines)
    y = 40 + size * 0.6 * n          # 上のほうに置く
    return {"kind": "text", "x": CW / 2, "y": y, "rot": 0, "scale": 1, "z": 10, "shadow": True,
            "text": "\n".join(lines), "family": "Noto Sans CJK JP", "size": size, "bold": True,
            "fill": "#ffffeb3b", "line1": "#ff000000", "width1": 12,
            "line2": "#ffffffff", "width2": 0}


def chara_items(casts):
    out = []
    spots = [(CW - 230, 1), (230, 0)]   # 1 人目は右、2 人目は左
    n = 0
    for c in casts:
        if n >= 2:
            break
        if not (c.path and os.path.exists(c.path)):
            continue
        sz = QImageReader(c.path).size()
        if not sz.isValid() or sz.height() <= 0:
            continue
        scale = 600 / sz.height()
        x, _ = spots[n]
        out.append({"kind": "image", "x": x, "y": CH - 600 * 0.5 + 30, "rot": 0, "scale": round(scale, 4),
                    "z": 5 + n, "shadow": False, "path": c.path, "outline": 8,
                    "outline_color": "#ffffffff", "flip": bool(c.flip) if n == 0 else not bool(c.flip)})
        n += 1
    return out


def make_kazari(proj, t, text, name="動画"):
    os.makedirs(KAZARI_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    safe = "".join(ch for ch in name if ch not in '/\\\\:*?"<>|')[:40] or "動画"
    png = os.path.join(KAZARI_DIR, f"{safe}_{stamp}_bg.png")
    bg = frame_image(proj, t, png) or ""
    d = {"app": "kazari-mado", "version": 1,
         "bg": {"color": "#202020", "path": bg, "dim": 0},
         "items": chara_items(proj.casts) + [text_item(text)]}
    path = os.path.join(KAZARI_DIR, f"{safe}_{stamp}.kazari")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    return path, bool(bg)


def open_in_kazari(path):
    exe = kazari_exe()
    if not exe:
        return False
    subprocess.Popen([exe, path], start_new_session=True)
    return True
