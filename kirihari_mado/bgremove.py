"""背景を透明にする（白など単色の背景の絵 → 立ち絵用の透明 PNG）"""
from __future__ import annotations

import os
from bisect import bisect_right

import numpy as np
from PySide6.QtGui import QImage


def to_array(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    buf = np.frombuffer(img.constBits(), np.uint8, count=h * bpl).reshape(h, bpl)
    return buf[:, :w * 4].reshape(h, w, 4).copy()


def to_image(arr: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    return QImage(arr.data, w, h, 4 * w, QImage.Format.Format_RGBA8888).copy()


def has_transparent_edge(img: QImage) -> bool:
    """もう背景が透明かどうか（ふちの半分以上が透明なら透明とみなす）"""
    if not img.hasAlphaChannel():
        return False
    a = to_array(img)[:, :, 3]
    border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    return (border < 128).mean() > 0.5


def _row_runs(row: np.ndarray):
    """True が続く区間 [(start, end), ...]"""
    d = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
    s = np.flatnonzero(d == 1)
    e = np.flatnonzero(d == -1)
    return list(zip(s.tolist(), e.tolist()))


def _connected_to_border(cand: np.ndarray) -> np.ndarray:
    """cand のうち、絵のふちとつながっている所（行ごとの区間をたどる塗りつぶし）"""
    H, W = cand.shape
    runs = [_row_runs(cand[y]) for y in range(H)]
    starts = [[r[0] for r in rr] for rr in runs]
    seen = [bytearray(len(rr)) for rr in runs]
    stack = []
    for y in range(H):
        for i, (s, e) in enumerate(runs[y]):
            if y in (0, H - 1) or s == 0 or e == W:
                stack.append((y, i))
    out = np.zeros_like(cand)
    while stack:
        y, i = stack.pop()
        if seen[y][i]:
            continue
        seen[y][i] = 1
        s, e = runs[y][i]
        out[y, s:e] = True
        for ny in (y - 1, y + 1):
            if 0 <= ny < H and runs[ny]:
                j = bisect_right(starts[ny], e - 1) - 1
                while j >= 0 and runs[ny][j][1] > s:
                    if not seen[ny][j]:
                        stack.append((ny, j))
                    j -= 1
    return out


def remove_bg(img: QImage, tol: int = 40, holes: bool = False) -> QImage:
    """tol: どのくらい背景に似た色まで消すか（5〜150）
    holes: 腕と体のすき間など、囲まれた所も消す"""
    a = to_array(img)
    rgb = a[:, :, :3].astype(np.float32)
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    bg = np.median(border, axis=0)
    dist = np.sqrt(((rgb - bg) ** 2).sum(axis=2))
    cand = dist < tol
    bgmask = cand if holes else _connected_to_border(cand)
    fg = ~bgmask
    alpha = np.where(fg, 255.0, 0.0)
    # ふち（背景のとなり）をなめらかにして、白いふちどりを取る
    nb = np.zeros_like(fg)
    nb[1:] |= bgmask[:-1]
    nb[:-1] |= bgmask[1:]
    nb[:, 1:] |= bgmask[:, :-1]
    nb[:, :-1] |= bgmask[:, 1:]
    edge = fg & nb
    k = np.clip(dist / (tol * 2.5), 0.25, 1.0)
    alpha = np.where(edge, 255.0 * k, alpha)
    kk = np.where(edge, k, 1.0)[:, :, None]
    rgb = np.where(edge[:, :, None], (rgb - bg * (1 - kk)) / np.maximum(kk, 0.01), rgb)
    out = np.empty_like(a)
    out[:, :, :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    out[:, :, 3] = np.minimum(alpha, a[:, :, 3]).astype(np.uint8)
    out[bgmask] = 0
    return to_image(out)


def output_path(path: str) -> str:
    base = os.path.splitext(path)[0]
    out = base + "_透過.png"
    n = 2
    while os.path.exists(out):
        out = f"{base}_透過{n}.png"
        n += 1
    return out
