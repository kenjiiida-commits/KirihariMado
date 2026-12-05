"""PSD（Photoshop の画像）を読んで、レイヤーを重ねる

ずんだもん・四国めたんなどの立ち絵は、目・口・眉・腕などがレイヤーに分かれた PSD で
配られていることが多い。ここでは外部のライブラリを使わずに、
- レイヤーと、フォルダ（グループ）の木
- 表示する／しないを選んで重ねた絵
を作る。8 bit の RGB（いちばんよくある形）に対応。

PSDTool の書き方にも対応する：
- 名前が「*」で始まるレイヤーは、同じフォルダの中で 1 つだけ表示する（目のパターンなど）
- 名前が「!」で始まるレイヤーは、いつも表示する
"""
from __future__ import annotations

import struct
import zlib

import numpy as np
from PySide6.QtGui import QImage


class PsdError(Exception):
    pass


class Layer:
    """レイヤー、またはフォルダ"""

    def __init__(self, name="", group=False):
        self.name = name
        self.group = group
        self.children: list[Layer] = []     # 下から上の順
        self.parent: Layer | None = None
        self.visible = True
        self.opacity = 255
        self.blend = "norm"
        self.clip = False
        self.rect = (0, 0, 0, 0)            # top, left, bottom, right
        self.rgba = None                    # np.uint8 (h, w, 4)
        self.mask = None                    # (top, left, bottom, right, default, np.uint8 (h, w))
        self.id = 0

    # PSDTool の書き方
    @property
    def radio(self):
        return self.name.startswith("*")

    @property
    def forced(self):
        return self.name.startswith("!")

    @property
    def label(self):
        n = self.name
        while n[:1] in ("*", "!"):
            n = n[1:]
        return n.split(":")[0] or "（名前なし）"

    def path(self):
        p, n = [], self
        while n is not None and n.parent is not None:
            p.append(n.label)
            n = n.parent
        return "/".join(reversed(p))

    def walk(self):
        for c in self.children:
            yield c
            if c.group:
                yield from c.walk()

    def __repr__(self):
        return f"<Layer {self.path()!r}{' group' if self.group else ''}>"


class Psd:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        self.root = Layer("", group=True)
        self.width = self.height = 0
        self._parse()

    # ------------------------------------------------------------ 読み込み
    def _parse(self):
        d = self.data
        if d[:4] != b"8BPS":
            raise PsdError("PSD ファイルではないようです")
        ver, = struct.unpack(">H", d[4:6])
        if ver != 1:
            raise PsdError("この形（PSB・大きな PSD）にはまだ対応していません")
        ch, h, w, depth, mode = struct.unpack(">HIIHH", d[12:26])
        if depth != 8:
            raise PsdError(f"{depth} bit の PSD にはまだ対応していません（8 bit で保存し直してください）")
        if mode not in (3,):
            raise PsdError("RGB 以外（CMYK・グレーなど）の PSD にはまだ対応していません")
        self.width, self.height = w, h
        pos = 26
        n, = struct.unpack(">I", d[pos:pos + 4])          # カラーモード
        pos += 4 + n
        n, = struct.unpack(">I", d[pos:pos + 4])          # 画像リソース
        pos += 4 + n
        n, = struct.unpack(">I", d[pos:pos + 4])          # レイヤーとマスク
        lm_end = pos + 4 + n
        pos += 4
        if n == 0:
            raise PsdError("レイヤーのない PSD です（ふつうの画像として開いてください）")
        n2, = struct.unpack(">I", d[pos:pos + 4])
        pos += 4
        if n2 == 0:
            # 16 bit などは「追加のレイヤー情報」に入る。ここでは対応しない
            raise PsdError("この PSD のレイヤーは読めませんでした")
        self._parse_layers(pos, pos + n2)
        del lm_end

    def _parse_layers(self, pos, end):
        d = self.data
        count, = struct.unpack(">h", d[pos:pos + 2])
        count = abs(count)
        pos += 2
        recs = []
        for _ in range(count):
            t, l, b, r, nch = struct.unpack(">iiiiH", d[pos:pos + 18])
            pos += 18
            chans = []
            for _c in range(nch):
                cid, ln = struct.unpack(">hI", d[pos:pos + 6])
                chans.append((cid, ln))
                pos += 6
            sig, key, op, clip, flags, _f, xl = struct.unpack(">4s4sBBBBI", d[pos:pos + 16])
            pos += 16
            xend = pos + xl
            # マスク
            mlen, = struct.unpack(">I", d[pos:pos + 4])
            mrec = None
            if mlen >= 20:
                mt, ml, mb, mr, mdef, mflags = struct.unpack(">iiiiBB", d[pos + 4:pos + 22])
                mrec = (mt, ml, mb, mr, mdef, mflags)
            pos += 4 + mlen
            blen, = struct.unpack(">I", d[pos:pos + 4])
            pos += 4 + blen
            nl = d[pos]
            raw_name = d[pos + 1:pos + 1 + nl]
            pos += ((1 + nl + 3) // 4) * 4
            name = None
            section = None
            sect_key = None
            while pos + 12 <= xend:
                s2, k2, ln = struct.unpack(">4s4sI", d[pos:pos + 12])
                if s2 not in (b"8BIM", b"8B64"):
                    break
                body = d[pos + 12:pos + 12 + ln]
                if k2 == b"luni" and len(body) >= 4:
                    cnt, = struct.unpack(">I", body[:4])
                    try:
                        name = body[4:4 + cnt * 2].decode("utf-16-be")
                    except UnicodeDecodeError:
                        pass
                elif k2 in (b"lsct", b"lsdk") and len(body) >= 4:
                    section, = struct.unpack(">I", body[:4])
                    if len(body) >= 12:
                        sect_key = body[8:12].decode("latin-1")
                pos += 12 + ln
            pos = xend
            if name is None:
                for enc in ("cp932", "utf-8", "latin-1"):
                    try:
                        name = raw_name.decode(enc)
                        break
                    except UnicodeDecodeError:
                        continue
            recs.append(dict(rect=(t, l, b, r), chans=chans, blend=key.decode("latin-1"), opacity=op,
                             clip=bool(clip), hidden=bool(flags & 2), name=name.rstrip("\x00"),
                             section=section, sect_key=sect_key, mask=mrec))
        # 絵のデータ
        for rec in recs:
            t, l, b, r = rec["rect"]
            lw, lh = r - l, b - t
            planes = {}
            for cid, ln in rec["chans"]:
                if cid == -2 and rec["mask"]:
                    mt, ml, mb, mr = rec["mask"][:4]
                    cw, chh = mr - ml, mb - mt
                else:
                    cw, chh = lw, lh
                try:
                    planes[cid] = self._channel(pos, ln, cw, chh)
                except Exception:   # noqa: BLE001  壊れた 1 枚で全部を止めない
                    planes[cid] = None
                pos += ln
            rec["planes"] = planes
        # 木を作る（下から上の順に並んでいる）
        stack = [self.root]
        nid = 0
        for rec in recs:
            sec = rec["section"]
            if sec == 3:                    # フォルダのおわり（下側の目印）
                g = Layer("", group=True)
                g.parent = stack[-1]
                stack[-1].children.append(g)
                stack.append(g)
                continue
            if sec in (1, 2) and len(stack) > 1:
                g = stack.pop()
                g.name = rec["name"]
                g.visible = not rec["hidden"]
                g.opacity = rec["opacity"]
                g.blend = rec["sect_key"] or rec["blend"]
                nid += 1
                g.id = nid
                continue
            L = Layer(rec["name"])
            L.parent = stack[-1]
            L.visible = not rec["hidden"]
            L.opacity = rec["opacity"]
            L.blend = rec["blend"]
            L.clip = rec["clip"]
            L.rect = rec["rect"]
            t, l, b, r = rec["rect"]
            pl = rec["planes"]
            if r > l and b > t and all(pl.get(c) is not None for c in (0, 1, 2)):
                a = pl.get(-1)
                if a is None:
                    a = np.full((b - t, r - l), 255, np.uint8)
                L.rgba = np.dstack([pl[0], pl[1], pl[2], a])
            m = rec["mask"]
            if m and pl.get(-2) is not None and not (m[5] & 2):
                L.mask = (m[0], m[1], m[2], m[3], m[4], pl[-2])
            nid += 1
            L.id = nid
            stack[-1].children.append(L)

    def _channel(self, pos, ln, w, h):
        d = self.data
        if w <= 0 or h <= 0:
            return None
        comp, = struct.unpack(">H", d[pos:pos + 2])
        body = d[pos + 2:pos + ln]
        if comp == 0:
            return np.frombuffer(body[:w * h], np.uint8).reshape(h, w).copy()
        if comp == 1:
            counts = np.frombuffer(body[:2 * h], ">u2")
            out = bytearray()
            p = 2 * h
            for c in counts:
                out += _unpackbits(body[p:p + int(c)], w)
                p += int(c)
            return np.frombuffer(bytes(out), np.uint8).reshape(h, w).copy()
        if comp in (2, 3):
            raw = zlib.decompress(body)
            a = np.frombuffer(raw[:w * h], np.uint8).reshape(h, w).copy()
            if comp == 3:
                a = np.cumsum(a, axis=1, dtype=np.uint8)
            return a
        raise PsdError(f"知らない圧縮の形です（{comp}）")

    # ------------------------------------------------------------ 表示の決まり
    def layers(self):
        return list(self.root.walk())

    def by_id(self, i):
        for L in self.root.walk():
            if L.id == i:
                return L
        return None

    def default_state(self):
        """PSD に保存されていたときの表示 → {id: bool}"""
        st = {L.id: L.visible for L in self.root.walk()}
        return fix_state(self.root, st)

    # ------------------------------------------------------------ 重ねる
    def composite(self, state, crop=None, step=1) -> QImage:
        """state（{id: 表示するか}）のとおりに重ねた絵。crop=(x, y, w, h) で切り抜く。
        step > 1 なら、step ごとに 1 つ間引いた小さな絵（見本用。速い）"""
        if step <= 1 and crop:
            return _qimage(self.composite_array(state, crop))
        self.step = max(1, int(step))
        self.region = None
        H, W = -(-self.height // self.step), -(-self.width // self.step)
        canvas = np.zeros((H, W, 4), np.float32)
        try:
            self._draw_group(self.root, canvas, state, 1.0)
        finally:
            self.step = 1
        out = _to_uint8(canvas)
        if crop:
            k = max(1, int(step))
            x, y, w, h = (v // k for v in crop)
            out = np.ascontiguousarray(out[y:y + max(1, h), x:x + max(1, w)])
        return _qimage(out)

    def composite_array(self, state, rect):
        """rect=(x, y, w, h) の所だけを重ねる（そこ以外は計算しないので速い）→ np.uint8 (h, w, 4)"""
        x, y, w, h = rect
        self.step = 1
        self.region = (y, x, h, w)
        canvas = np.zeros((h, w, 4), np.float32)
        try:
            self._draw_group(self.root, canvas, state, 1.0)
        finally:
            self.region = None
        return _to_uint8(canvas)

    def _draw_group(self, g, canvas, state, op):
        base = None       # クリッピングの土台：(y0, y1, x0, x1, アルファ) か "hidden"
        for L in g.children:
            vis = state.get(L.id, L.visible) or L.forced
            if not L.clip:
                base = None
            if not vis:
                if not L.clip:
                    base = "hidden"
                continue
            if L.group:
                o = op * L.opacity / 255.0
                sub = None
                if L.blend == "pass" and L.opacity == 255:
                    self._draw_group(L, canvas, state, o)
                else:
                    sub = np.zeros_like(canvas)
                    self._draw_group(L, sub, state, 1.0)
                    _blend(canvas, sub, "norm" if L.blend == "pass" else L.blend, o)
                base = None
                i = g.children.index(L)
                if i + 1 < len(g.children) and g.children[i + 1].clip:
                    # フォルダの上にクリッピングされたレイヤー：フォルダの形を土台にする
                    if sub is None:
                        sub = np.zeros_like(canvas)
                        self._draw_group(L, sub, state, 1.0)
                    base = (0, canvas.shape[0], 0, canvas.shape[1], sub[..., 3] * (L.opacity / 255.0))
                continue
            if L.rgba is None:
                if not L.clip:
                    base = "hidden"
                continue
            if L.clip and base == "hidden":
                continue
            part = self._layer_part(L)
            if part is None:
                if not L.clip:
                    base = "hidden"
                continue
            y0, y1, x0, x1, arr = part
            if L.clip and base is not None:
                by0, by1, bx0, bx1, ba = base
                iy0, iy1, ix0, ix1 = max(y0, by0), min(y1, by1), max(x0, bx0), min(x1, bx1)
                if iy1 <= iy0 or ix1 <= ix0:
                    continue
                arr = arr[iy0 - y0:iy1 - y0, ix0 - x0:ix1 - x0].copy()
                arr[..., 3] *= ba[iy0 - by0:iy1 - by0, ix0 - bx0:ix1 - bx0]
                y0, y1, x0, x1 = iy0, iy1, ix0, ix1
            _blend(canvas[y0:y1, x0:x1], arr, L.blend, op * L.opacity / 255.0)
            if not L.clip:
                base = (y0, y1, x0, x1, arr[..., 3].copy())

    def _layer_part(self, L):
        """レイヤーの絵を、キャンバスに収まる所だけ (y0, y1, x0, x1, RGBA float) で（間引いたキャンバスの座標）"""
        k = getattr(self, "step", 1)
        t, l, b, r = L.rect
        ry, rx, rh, rw = getattr(self, "region", None) or (0, 0, self.height, self.width)
        y0, x0 = max(0, t, ry), max(0, l, rx)
        y1, x1 = min(self.height, b, ry + rh), min(self.width, r, rx + rw)
        if y1 <= y0 or x1 <= x0:
            return None
        # k の倍数の所だけ使う
        gy0, gx0 = -(-y0 // k) * k, -(-x0 // k) * k
        if gy0 >= y1 or gx0 >= x1:
            return None
        src = L.rgba[gy0 - t:y1 - t:k, gx0 - l:x1 - l:k]
        arr = src.astype(np.float32) / 255.0
        cy0, cx0 = gy0 // k - ry // k, gx0 // k - rx // k
        cy1, cx1 = cy0 + arr.shape[0], cx0 + arr.shape[1]
        if L.mask is not None:
            mt, ml, mb, mr, mdef, m = L.mask
            mm = np.full(arr.shape[:2], mdef / 255.0, np.float32)
            iy0, iy1 = max(gy0, -(-mt // k) * k), min(y1, mb)
            ix0, ix1 = max(gx0, -(-ml // k) * k), min(x1, mr)
            if iy1 > iy0 and ix1 > ix0:
                iy0, ix0 = -(-iy0 // k) * k, -(-ix0 // k) * k
                part = m[iy0 - mt:iy1 - mt:k, ix0 - ml:ix1 - ml:k] / 255.0
                oy, ox = (iy0 - gy0) // k, (ix0 - gx0) // k
                mm[oy:oy + part.shape[0], ox:ox + part.shape[1]] = part
            arr[..., 3] *= mm
        return cy0, cy1, cx0, cx1, arr

    def bbox(self, states):
        """いくつかの表示のしかたで、絵がある所をぜんぶ含む四角 (x, y, w, h)"""
        x0, y0, x1, y1 = self.width, self.height, 0, 0
        for st in states:
            for L in self.root.walk():
                if L.group or L.rgba is None or not (st.get(L.id, L.visible) or L.forced):
                    continue
                if not _shown(L, st):
                    continue
                t, l, b, r = L.rect
                a = L.rgba[..., 3]
                ys, xs = np.nonzero(a > 8)
                if len(xs) == 0:
                    continue
                x0, y0 = min(x0, l + xs.min()), min(y0, t + ys.min())
                x1, y1 = max(x1, l + xs.max() + 1), max(y1, t + ys.max() + 1)
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(self.width, x1), min(self.height, y1)
        if x1 <= x0 or y1 <= y0:
            return (0, 0, self.width, self.height)
        pad = 4
        x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
        x1, y1 = min(self.width, x1 + pad), min(self.height, y1 + pad)
        return (int(x0), int(y0), int(x1 - x0), int(y1 - y0))


def changed_rect(psd, st0, st1):
    """2 つの表示のしかたで、見た目が変わりうる所 (x, y, w, h)。変わらなければ None"""
    x0, y0, x1, y1 = psd.width, psd.height, 0, 0
    for L in psd.root.walk():
        a = (st0.get(L.id, L.visible) or L.forced) and _shown(L, st0)
        b = (st1.get(L.id, L.visible) or L.forced) and _shown(L, st1)
        if a == b or L.group or L.rgba is None:
            continue
        t, l, bb, r = L.rect
        x0, y0, x1, y1 = min(x0, l), min(y0, t), max(x1, r), max(y1, bb)
    if x1 <= x0 or y1 <= y0:
        return None
    pad = 2
    x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
    x1, y1 = min(psd.width, x1 + pad), min(psd.height, y1 + pad)
    return (x0, y0, x1 - x0, y1 - y0)


def _shown(L, st):
    n = L.parent
    while n is not None and n.parent is not None:
        if not (st.get(n.id, n.visible) or n.forced):
            return False
        n = n.parent
    return True


def fix_state(root, st):
    """「*」のレイヤーは、同じフォルダの中で 1 つだけ表示にそろえる"""
    st = dict(st)

    def go(g):
        radios = [c for c in g.children if c.radio]
        if radios:
            on = [c for c in radios if st.get(c.id)]
            keep = on[-1] if on else radios[-1]
            for c in radios:
                st[c.id] = c is keep
        for c in g.children:
            if c.forced:
                st[c.id] = True
            if c.group:
                go(c)

    go(root)
    return st


def set_visible(root, st, layer, on):
    """レイヤーの表示を切り替える（「*」なら同じフォルダのほかを消す）。親フォルダも表示にする"""
    st = dict(st)
    if layer.forced:
        return st
    if layer.radio and layer.parent is not None:
        if not on:
            return st          # 「*」は、ほかを選ぶことで切り替える
        for c in layer.parent.children:
            if c.radio:
                st[c.id] = False
    st[layer.id] = on
    if on:
        n = layer.parent
        while n is not None and n.parent is not None:
            st[n.id] = True
            n = n.parent
    return st


# ---------------------------------------------------------------- 小道具
def _unpackbits(src: bytes, w: int) -> bytes:
    out = bytearray()
    i, n = 0, len(src)
    while i < n and len(out) < w:
        c = src[i]
        i += 1
        if c < 128:
            out += src[i:i + c + 1]
            i += c + 1
        elif c > 128:
            out += bytes([src[i]]) * (257 - c)
            i += 1
    if len(out) < w:
        out += bytes(w - len(out))
    return bytes(out[:w])


def _blend(dst, src, mode, op):
    """dst, src：まっすぐな（掛けていない）RGBA の float。dst に src を重ねる"""
    sa = src[..., 3:4] * op
    if not np.any(sa):
        return
    da = dst[..., 3:4]
    sc, dc = src[..., :3], dst[..., :3]
    if mode == "mul ":
        bc = sc * dc
    elif mode == "scrn":
        bc = 1 - (1 - sc) * (1 - dc)
    elif mode in ("lddg", "lbrn"):     # 加算・リニアライト（近いもの）
        bc = np.clip(sc + dc, 0, 1) if mode == "lddg" else np.clip(sc + dc - 1, 0, 1)
    elif mode == "over":
        bc = np.where(dc < 0.5, 2 * sc * dc, 1 - 2 * (1 - sc) * (1 - dc))
    elif mode == "hLit":
        bc = np.where(sc < 0.5, 2 * sc * dc, 1 - 2 * (1 - sc) * (1 - dc))
    elif mode == "sLit":
        bc = np.where(sc < 0.5, dc - (1 - 2 * sc) * dc * (1 - dc), dc + (2 * sc - 1) * (np.sqrt(dc) - dc))
    elif mode == "dark":
        bc = np.minimum(sc, dc)
    elif mode == "lite":
        bc = np.maximum(sc, dc)
    elif mode == "div ":     # 覆い焼き（カラー）
        bc = np.clip(np.where(sc >= 1, 1, dc / np.maximum(1e-4, 1 - sc)), 0, 1)
    else:
        bc = sc
    # 下に何もないところは、そのままの色
    mixed = (1 - da) * sc + da * bc
    oa = sa + da * (1 - sa)
    oc = (mixed * sa + dc * da * (1 - sa)) / np.maximum(oa, 1e-6)
    dst[..., :3] = oc
    dst[..., 3:4] = oa


def _to_uint8(a):
    return (np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8)


def _qimage(a: np.ndarray) -> QImage:
    a = np.ascontiguousarray(a)
    h, w = a.shape[:2]
    img = QImage(a.data, w, h, 4 * w, QImage.Format.Format_RGBA8888)
    return img.copy()
