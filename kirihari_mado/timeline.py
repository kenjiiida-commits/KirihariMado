"""タイムライン：ここで直接「並べる・切る・動かす」"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal, QRectF, QPointF
from PySide6.QtGui import QColor, QPainter, QPen, QFont, QPolygonF, QPainterPath, QImage
from PySide6.QtWidgets import QWidget, QMenu

from .media import fmt_time

ROWS = [("clip", "🎬 映像"), ("voice", "🗣 声"), ("telop", "💬 テロップ"), ("overlay", "✨ 重ね"),
        ("chara", "🧍 キャラ"), ("bgm", "♪ BGM")]
COLORS = {"clip": "#3d7bd9", "image": "#2f9bb0", "voice": "#3aa65a", "telop": "#d9902f", "bgm": "#8a5cc7", "chara": "#c25a8c",
          "ov_image": "#5a8f3c", "ov_sound": "#b0475a", "ov_zoom": "#6a6a6a"}
HEAD_W = 128
RULER_H = 26
ROW_H = {"clip": 66, "voice": 38, "telop": 36, "overlay": 34, "chara": 36, "bgm": 26}
EDGE = 7          # 端をつまめる幅(px)
SNAP = 8          # 吸い付く距離(px)


class Timeline(QWidget):
    seek = Signal(float)                 # 再生位置を動かした
    selected = Signal(str, int)          # 選んだもの（"" = なし）
    about_to_change = Signal()           # 変更の直前（元に戻す用）
    changed = Signal()                   # 変更が終わった
    hint = Signal(str)                   # 画面下の説明文
    files_dropped = Signal(str, list, float)
    context = Signal(str, int, float, object)  # 右クリック (種類, 番号, 時刻, QMenu)
    add_requested = Signal(str, object)  # 段の名前の横の「＋」を押した（段, 画面の位置）

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proj = None
        self.pps = 50.0
        self.playhead = 0.0
        self.sel = ("", -1)
        self.drag = None
        self.cache = None          # MediaCache（波形・サムネイル）
        self._img_thumbs = {}
        self._peaks = {}
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        h = RULER_H + sum(ROW_H.values()) + len(ROWS) * 2 + 4
        self.setMinimumHeight(h)

    # ------------------------------------------------------------
    def set_project(self, p):
        self.proj = p
        self.relayout()

    def relayout(self):
        total = self.proj.total_length() if self.proj else 0
        self.setMinimumWidth(int(HEAD_W + (total + 20) * self.pps))
        self.update()

    def set_playhead(self, t):
        self.playhead = t
        self.update()

    def set_selection(self, kind, idx):
        self.sel = (kind, idx)
        self.update()

    def x_of(self, t):
        return HEAD_W + t * self.pps

    def t_of(self, x):
        return max(0.0, (x - HEAD_W) / self.pps)

    _plus_hover = ""

    def _head_x(self):
        """見出しを描く左はし（横に動かしたときも見える所）"""
        return max(0, self.visibleRegion().boundingRect().left())

    def _plus_rect(self, kind):
        top = self.row_top(kind)
        h = min(24, ROW_H[kind] - 6)
        return QRectF(self._head_x() + HEAD_W - 34, top + (ROW_H[kind] - h) / 2, 28, h)

    def _plus_at(self, pos):
        for k, _ in ROWS:
            if self._plus_rect(k).contains(pos):
                return k
        return ""

    def row_top(self, kind):
        y = RULER_H + 2
        for k, _ in ROWS:
            if k == kind:
                return y
            y += ROW_H[k] + 2
        return y

    def row_at(self, y):
        for k, _ in ROWS:
            top = self.row_top(k)
            if top <= y < top + ROW_H[k]:
                return k
        return ""

    # ------------------------------------------------------------
    def _lanes(self, kind):
        if kind == "voice":
            items = [(v.start, v.end) for v in self.proj.voices]
        elif kind == "overlay":
            items = [(o.start, o.end) for o in self.proj.overlays]
        else:
            items = [(t.start, t.end) for t in self.proj.telops]
        ends, lane_of = [], {}
        for i in sorted(range(len(items)), key=lambda k: items[k][0]):
            st, en = items[i]
            for ln, e in enumerate(ends):
                if e <= st + 1e-6:
                    ends[ln] = en
                    lane_of[i] = ln
                    break
            else:
                ends.append(en)
                lane_of[i] = len(ends) - 1
        n = max(1, min(3, len(ends)))
        return {i: (min(ln, n - 1), n) for i, ln in lane_of.items()}

    def blocks(self):
        """(kind, idx, start, end, rect)"""
        p = self.proj
        if not p:
            return []
        out = []
        t = 0.0
        top = self.row_top("clip")
        for i, c in enumerate(p.clips):
            out.append(("clip", i, t, t + c.length,
                        QRectF(self.x_of(t), top + 3, max(4.0, c.length * self.pps - 2), ROW_H["clip"] - 6)))
            t += c.length
        for kind, items in (("voice", p.voices), ("telop", p.telops), ("overlay", p.overlays)):
            lanes = self._lanes(kind)
            top = self.row_top(kind)
            for i, it in enumerate(items):
                ln, n = lanes.get(i, (0, 1))
                h = (ROW_H[kind] - 6) / n
                out.append((kind, i, it.start, it.end,
                            QRectF(self.x_of(it.start), top + 3 + ln * h,
                                   max(4.0, (it.end - it.start) * self.pps - 2), h - (1 if n > 1 else 0))))
        L = max(p.total_length(), 1.0)
        n = len(p.casts)
        if n:
            top = self.row_top("chara")
            h = (ROW_H["chara"] - 6) / n
            for i in range(n):
                out.append(("chara", i, 0.0, L, QRectF(self.x_of(0), top + 3 + i * h, L * self.pps - 2,
                                                       h - (1 if n > 1 else 0))))
        if p.bgm.path:
            top = self.row_top("bgm")
            out.append(("bgm", 0, 0.0, L, QRectF(self.x_of(0), top + 3, L * self.pps - 2, ROW_H["bgm"] - 6)))
        return out

    def _trimmable(self, kind, idx):
        if kind == "clip":
            return True
        if kind == "telop":
            return not self.proj.telops[idx].voice_uid
        if kind == "overlay":
            return self.proj.overlays[idx].kind != "sound"
        return False

    def hit(self, pos):
        for kind, idx, st, en, r in reversed(self.blocks()):
            if r.adjusted(-2, 0, 2, 0).contains(pos):
                part = "body"
                if self._trimmable(kind, idx) and r.width() > EDGE * 3:
                    if pos.x() - r.left() <= EDGE:
                        part = "left"
                    elif r.right() - pos.x() <= EDGE:
                        part = "right"
                return kind, idx, part
        return None

    # ------------------------------------------------------------
    def _snap_points(self, exclude=None):
        pts = [self.playhead, 0.0]
        t = 0.0
        for c in self.proj.clips:
            t += c.length
            pts.append(t)
        for i, v in enumerate(self.proj.voices):
            if exclude != ("voice", i):
                pts += [v.start, v.end]
        for i, tp in enumerate(self.proj.telops):
            if exclude != ("telop", i):
                pts += [tp.start, tp.end]
        for i, o in enumerate(self.proj.overlays):
            if exclude != ("overlay", i):
                pts += [o.start, o.end]
        for c in self.proj.chapters:
            pts.append(c.t)
        return pts

    def snap(self, t, exclude=None, extra_len=None):
        """t（と t+extra_len）を近くの区切りに吸い付ける"""
        best, bd = t, SNAP / self.pps
        for p in self._snap_points(exclude):
            if abs(p - t) < bd:
                best, bd = p, abs(p - t)
            if extra_len is not None and abs(p - (t + extra_len)) < bd:
                best, bd = p - extra_len, abs(p - (t + extra_len))
        return max(0.0, best)

    # ------------------------------------------------------------
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#1e2023"))
        f = QFont(self.font())
        p.setFont(f)
        # 行の背景
        for k, name in ROWS:
            top = self.row_top(k)
            p.fillRect(QRectF(HEAD_W, top, self.width(), ROW_H[k]), QColor("#2a2d31"))
        # 目盛り
        p.fillRect(QRectF(0, 0, self.width(), RULER_H), QColor("#17181a"))
        step = next(s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if s * self.pps >= 60)
        small = QFont(f)
        small.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
        p.setFont(small)
        s = 0.0
        while self.x_of(s) < self.width():
            x = self.x_of(s)
            p.setPen(QColor("#777"))
            p.drawLine(QPointF(x, RULER_H - 8), QPointF(x, RULER_H))
            p.drawText(QPointF(x + 3, RULER_H - 10), fmt_time(s)[:-3] if step >= 1 else fmt_time(s)[:-1])
            p.setPen(QColor(255, 255, 255, 14))
            p.drawLine(QPointF(x, RULER_H), QPointF(x, self.height()))
            s += step
        p.setFont(f)
        # ブロック
        for kind, idx, st, en, r in self.blocks():
            label, col = self._label(kind, idx)
            col = QColor(col)
            is_sel = self.sel == (kind, idx)
            if self.drag and self.drag.get("kind") == kind and self.drag.get("idx") == idx \
                    and self.drag["mode"] == "reorder":
                col.setAlpha(90)
            p.setPen(QPen(QColor("#ffffff"), 2) if is_sel else QPen(col.darker(160), 1))
            p.setBrush(col.lighter(120) if is_sel else col)
            p.drawRoundedRect(r, 5, 5)
            if r.right() < e.rect().left() or r.left() > e.rect().right():
                continue
            if self.cache is not None:
                if kind == "clip":
                    self._paint_clip_media(p, idx, r, e.rect())
                elif kind == "voice":
                    v = self.proj.voices[idx]
                    env = self.cache.envelope(v.path)
                    if env:
                        self._paint_wave(p, env, r.adjusted(2, 2, -2, -2), 0.0, e.rect(), QColor(255, 255, 255, 80))
            if is_sel:
                p.setPen(QPen(QColor("#ffffff"), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r, 5, 5)
            if self._trimmable(kind, idx) and r.width() > EDGE * 3:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 90 if is_sel else 45))
                p.drawRoundedRect(QRectF(r.left() + 1, r.top() + 4, 4, r.height() - 8), 2, 2)
                p.drawRoundedRect(QRectF(r.right() - 5, r.top() + 4, 4, r.height() - 8), 2, 2)
            p.setPen(QColor("#ffffff"))
            p.save()
            p.setClipRect(r.adjusted(7, 0, -7, 0))
            if kind == "clip":
                txt = ("🖼 " if self.proj.clips[idx].kind == "image" else "") + label + "  " + fmt_time(en - st)
                p.setFont(small)
                tw = p.fontMetrics().horizontalAdvance(txt) + 10
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 150))
                p.drawRoundedRect(QRectF(r.left() + 4, r.top() + 3, min(tw, r.width() - 8), 17), 3, 3)
                p.setPen(QColor("#ffffff"))
                p.drawText(QRectF(r.left() + 9, r.top() + 3, r.width() - 14, 17),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)
                p.setFont(f)
            else:
                p.drawText(r.adjusted(7, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter, label)
            p.restore()
        # 並べ替え中の目印
        if self.drag and self.drag["mode"] == "reorder" and "insert" in self.drag:
            d = self.drag
            ins_t = self.proj.clip_offset(d["insert"])
            x = self.x_of(ins_t)
            top = self.row_top("clip")
            p.setPen(QPen(QColor("#ffe14d"), 3))
            p.drawLine(QPointF(x, top), QPointF(x, top + ROW_H["clip"]))
            c = self.proj.clips[d["idx"]]
            gx = d["mouse_x"] - d["grab"] * self.pps
            g = QRectF(gx, top + 8, c.length * self.pps, ROW_H["clip"] - 16)
            p.setBrush(QColor(61, 123, 217, 170))
            p.setPen(QPen(QColor("#ffe14d"), 2))
            p.drawRoundedRect(g, 5, 5)
        # 見出し（横に動かしても左に残る）と「＋」
        hx = self._head_x()
        for k, name in ROWS:
            top = self.row_top(k)
            p.fillRect(QRectF(hx, top, HEAD_W - 2, ROW_H[k]), QColor("#141517"))
            p.setPen(QColor("#e0e0e0"))
            p.drawText(QRectF(hx + 8, top, HEAD_W - 44, ROW_H[k]), Qt.AlignmentFlag.AlignVCenter, name)
            r = self._plus_rect(k)
            hot = self._plus_hover == k
            p.setPen(QPen(QColor("#5aa0ff" if hot else "#4a5058"), 1))
            p.setBrush(QColor("#2b7de9" if hot else "#26292e"))
            p.drawRoundedRect(r, 5, 5)
            p.setPen(QColor("#ffffff"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "＋")
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.fillRect(QRectF(hx, 0, HEAD_W - 2, RULER_H), QColor("#141517"))
        # チャプターの目印
        p.setFont(small)
        for c in self.proj.chapters if self.proj else []:
            x = self.x_of(c.t)
            p.setPen(QPen(QColor("#4fc3f7"), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, RULER_H), QPointF(x, self.height()))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#0288d1"))
            tw = p.fontMetrics().horizontalAdvance(c.title) + 12
            p.drawRoundedRect(QRectF(x, 1, tw, RULER_H - 10), 3, 3)
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(x + 6, 1, tw, RULER_H - 10), Qt.AlignmentFlag.AlignVCenter, c.title)
        p.setFont(f)
        # 再生位置
        x = self.x_of(self.playhead)
        p.setPen(QPen(QColor("#ff4d4d"), 2))
        p.drawLine(QPointF(x, 4), QPointF(x, self.height()))
        p.setBrush(QColor("#ff4d4d"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(x - 7, 2), QPointF(x + 7, 2), QPointF(x, 12)]))
        p.end()

    def _label(self, kind, idx):
        pr = self.proj
        if kind == "clip":
            c = pr.clips[idx]
            return os.path.basename(c.path), COLORS["image" if c.kind == "image" else "clip"]
        if kind == "voice":
            v = pr.voices[idx]
            return v.text or os.path.basename(v.path), COLORS["voice"]
        if kind == "telop":
            t = pr.telops[idx]
            return ("🔗" if t.voice_uid else "") + t.text.replace("\n", " "), COLORS["telop"]
        if kind == "chara":
            c = pr.casts[idx]
            img = ("📚 登録した立ち絵" if c.lib_id else os.path.basename(c.path)) if c.path else "立ち絵なし"
            return f"{c.name}：{img}" + ("（口パク）" if c.path_open else ""), COLORS["chara"]
        if kind == "overlay":
            o = pr.overlays[idx]
            if o.kind == "zoom":
                return f"🔍 ズーム ×{o.zoom:.1f}", COLORS["ov_zoom"]
            icon = "🔊 " if o.kind == "sound" else "🖼 "
            return icon + os.path.splitext(os.path.basename(o.path))[0], COLORS["ov_" + o.kind]
        n = len(getattr(pr.bgm, "parts", None) or [])
        return os.path.basename(pr.bgm.path) + (f"　🔀 ほか {n} か所で切り替え" if n else ""), COLORS["bgm"]

    # ---- サムネイルと波形 ----
    def _peak(self, env):
        k = (id(env), len(env))
        if k not in self._peaks:
            self._peaks[k] = max(env) or 1.0
        return self._peaks[k]

    def _paint_wave(self, p, env, rect, src0, vis, color, mirror=True, speed=1.0):
        peak = self._peak(env)
        p.setPen(QPen(color, 1.6))
        mid = rect.center().y()
        x0 = int(max(rect.left(), vis.left()))
        x1 = int(min(rect.right(), vis.right()))
        for x in range(x0, x1, 2):
            i = int((src0 + (x - rect.left()) / self.pps * speed) * 30)
            if 0 <= i < len(env):
                h = min(1.0, env[i] / peak) * rect.height()
                if h >= 1:
                    if mirror:
                        p.drawLine(QPointF(x, mid - h / 2), QPointF(x, mid + h / 2))
                    else:
                        p.drawLine(QPointF(x, rect.bottom()), QPointF(x, rect.bottom() - h))

    def _image_thumb(self, path, h):
        key = (path, h)
        if key not in self._img_thumbs:
            img = QImage(path)
            self._img_thumbs[key] = img.scaledToHeight(h, Qt.TransformationMode.SmoothTransformation) \
                if not img.isNull() else img
        return self._img_thumbs[key]

    def _paint_clip_media(self, p, idx, r, vis):
        c = self.proj.clips[idx]
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(r.adjusted(1, 1, -1, -1), 4, 4)
        p.setClipPath(clip)
        wave_h = 16 if c.kind == "video" and c.has_audio else 0
        th_h = int(r.height() - wave_h)
        imgs, step = [], 1.0
        if c.kind == "image":
            im = self._image_thumb(c.path, th_h)
            if not im.isNull():
                imgs = [im]
        else:
            th = self.cache.thumbs(c.path, c.src_duration)
            if th:
                step, imgs = th
        if imgs:
            tw = max(8.0, imgs[0].width() * th_h / max(1, imgs[0].height()))
            x = r.left()
            while x < r.right():
                if x + tw >= vis.left() and x <= vis.right():
                    k = 0 if c.kind == "image" else min(len(imgs) - 1, int((c.in_s + (x - r.left()) / self.pps * c.speed) / step))
                    p.drawImage(QRectF(x, r.top(), tw, th_h), imgs[k])
                x += tw
            p.fillRect(QRectF(r.left(), r.top(), r.width(), th_h), QColor(0, 0, 0, 40))
        if wave_h:
            wr = QRectF(r.left(), r.bottom() - wave_h, r.width(), wave_h)
            p.fillRect(wr, QColor(10, 30, 60, 200))
            env = self.cache.envelope(c.path)
            if env:
                self._paint_wave(p, env, wr.adjusted(0, 1, 0, -1), c.in_s, vis, QColor("#8fc1ff"), mirror=False,
                                 speed=c.speed)
        p.restore()

    # ------------------------------------------------------------
    def mousePressEvent(self, e):
        if not self.proj:
            return
        pos = e.position()
        t = self.t_of(pos.x())
        if e.button() == Qt.MouseButton.RightButton and pos.y() < RULER_H:
            for i, c in enumerate(self.proj.chapters):
                if abs(self.x_of(c.t) - pos.x()) < 40 and pos.x() >= self.x_of(c.t) - 6:
                    menu = QMenu(self)
                    self.context.emit("chapter", i, t, menu)
                    if not menu.isEmpty():
                        menu.exec(e.globalPosition().toPoint())
                    return
        if e.button() == Qt.MouseButton.RightButton:
            h = self.hit(pos)
            kind, idx = (h[0], h[1]) if h else ("", -1)
            self.sel = (kind, idx)
            self.selected.emit(kind, idx)
            menu = QMenu(self)
            self.context.emit(kind, idx, t, menu)
            if not menu.isEmpty():
                menu.exec(e.globalPosition().toPoint())
            self.update()
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        k = self._plus_at(pos)
        if k:
            self.add_requested.emit(k, e.globalPosition().toPoint())
            return
        hx = self._head_x()
        if hx <= pos.x() < hx + HEAD_W and pos.y() >= RULER_H:
            return                       # 見出しの所は何もしない
        if pos.y() < RULER_H or pos.x() < HEAD_W:
            self.drag = {"mode": "scrub"}
            self.seek.emit(t)
            return
        h = self.hit(pos)
        if not h:
            self.sel = ("", -1)
            self.selected.emit("", -1)
            self.drag = {"mode": "scrub"}
            self.seek.emit(t)
            self.update()
            return
        kind, idx, part = h
        self.sel = (kind, idx)
        self.selected.emit(kind, idx)
        d = {"kind": kind, "idx": idx, "part": part, "x0": pos.x(), "t0": t, "moved": False, "mode": ""}
        if kind == "clip":
            c = self.proj.clips[idx]
            d.update(in0=c.in_s, out0=c.out_s, off=self.proj.clip_offset(idx))
            d["mode"] = {"left": "trim_l", "right": "trim_r"}.get(part, "reorder_wait")
            d["grab"] = t - d["off"]
        elif kind == "voice":
            d.update(mode="move", st0=self.proj.voices[idx].start)
        elif kind == "overlay":
            o = self.proj.overlays[idx]
            d.update(mode={"left": "trim_l", "right": "trim_r"}.get(part, "move"), st0=o.start, en0=o.end)
        elif kind == "telop":
            tp = self.proj.telops[idx]
            v = self.proj.voice_by_uid(tp.voice_uid) if tp.voice_uid else None
            if v is not None:  # 声とつながっている → 声ごと動かす
                d.update(mode="move", kind="voice", idx=self.proj.voices.index(v), st0=v.start)
            else:
                d.update(mode={"left": "trim_l", "right": "trim_r"}.get(part, "move"), st0=tp.start, en0=tp.end)
        else:
            d["mode"] = "none"
        self.drag = d
        self.update()

    def _begin_change(self, d):
        if not d["moved"]:
            d["moved"] = True
            self.about_to_change.emit()

    def mouseMoveEvent(self, e):
        pos = e.position()
        t = self.t_of(pos.x())
        d = self.drag
        if not d:
            k = self._plus_at(pos)
            if k != self._plus_hover:
                self._plus_hover = k
                self.update()
            if k:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
                self.hint.emit(dict(ROWS)[k].split(" ", 1)[-1] + " を入れる")
                return
            self._hover(pos)
            return
        if d["mode"] == "scrub":
            self.seek.emit(t)
            return
        if d["mode"] == "none":
            return
        dt = t - d["t0"]
        if d["mode"] == "reorder_wait":
            if abs(pos.x() - d["x0"]) > 6:
                d["mode"] = "reorder"
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            else:
                return
        P = self.proj
        if d["mode"] == "reorder":
            d["mouse_x"] = pos.x()
            c = P.clips[d["idx"]]
            center = t - d["grab"] + c.length / 2
            others = [x for k, x in enumerate(P.clips) if k != d["idx"]]
            acc, ins = 0.0, len(others)
            for k, o in enumerate(others):
                if center < acc + o.length / 2:
                    ins = k
                    break
                acc += o.length
            d["insert_others"] = ins
            d["insert"] = ins if ins < d["idx"] else ins + 1
            self.update()
            return
        self._begin_change(d)
        kind, idx = d["kind"], d["idx"]
        if kind == "clip":
            c = P.clips[idx]
            if c.kind == "image":
                L0 = d["out0"] - d["in0"]
                if d["mode"] == "trim_r":
                    end = self.snap(d["off"] + L0 + dt) - d["off"]
                    c.out_s = round(max(0.1, end), 2)
                else:
                    c.out_s = round(max(0.1, L0 - dt), 2)
                c.in_s = 0.0
            elif d["mode"] == "trim_l":
                c.in_s = round(min(max(0.0, d["in0"] + dt * c.speed), c.out_s - 0.1), 3)
            else:
                end_t = self.snap(d["off"] + (d["out0"] - d["in0"]) + dt)
                c.out_s = round(min(c.src_duration, max(c.in_s + 0.1, d["in0"] + (end_t - d["off"]) * c.speed)), 3)
            self.hint.emit(f"使う長さ {fmt_time(c.length)}")
        elif kind == "voice":
            v = P.voices[idx]
            v.start = round(self.snap(d["st0"] + dt, ("voice", idx), v.length), 2)
            P.sync_linked_telops()
            self.hint.emit(f"声の開始 {fmt_time(v.start)}")
        elif kind in ("telop", "overlay"):
            tp = P.telops[idx] if kind == "telop" else P.overlays[idx]
            if d["mode"] == "move":
                L = d["en0"] - d["st0"]
                tp.start = round(self.snap(d["st0"] + dt, (kind, idx), L), 2)
                tp.end = tp.start + L
            elif d["mode"] == "trim_l":
                tp.start = round(min(self.snap(d["st0"] + dt, (kind, idx)), tp.end - 0.1), 2)
            else:
                tp.end = round(max(self.snap(d["en0"] + dt, (kind, idx)), tp.start + 0.1), 2)
            self.hint.emit(f"{'テロップ' if kind == 'telop' else '重ね'} {fmt_time(tp.start)} 〜 {fmt_time(tp.end)}")
        self.relayout()
        self.seek.emit(self.playhead)   # プレビューを更新

    def mouseReleaseEvent(self, e):
        d = self.drag
        self.drag = None
        self.setCursor(Qt.CursorShape.ArrowCursor)
        if not d:
            return
        if d["mode"] == "reorder":
            P = self.proj
            ins = d.get("insert_others", d["idx"])
            if ins != d["idx"]:
                self.about_to_change.emit()
                c = P.clips.pop(d["idx"])
                P.clips.insert(ins, c)
                self.sel = ("clip", ins)
                self.selected.emit("clip", ins)
                self.changed.emit()
            self.relayout()
        elif d.get("moved"):
            self.changed.emit()
        self.update()

    def mouseDoubleClickEvent(self, e):
        h = self.hit(e.position())
        if h and h[0] in ("telop", "voice"):
            self.selected.emit(h[0], h[1])
            self.context.emit("edit_text", h[1], 0.0, h[0])

    def _hover(self, pos):
        if pos.y() < RULER_H:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.hint.emit("クリック・ドラッグで再生位置を動かせます")
            return
        h = self.hit(pos)
        if not h:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.hint.emit("空いている所をクリックすると再生位置が動きます。ファイルをここへドラッグしても入れられます")
            return
        kind, idx, part = h
        if part in ("left", "right"):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            self.hint.emit("つまんで左右に動かすと、長さを切り詰めたり伸ばしたりできます")
        elif kind == "clip":
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.hint.emit("ドラッグで順番を入れ替え ／ 両端をつまむと長さを変更 ／ 右クリックでメニュー")
        elif kind in ("voice", "telop"):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.hint.emit("ドラッグで時間を動かせます ／ ダブルクリックで文字を直す ／ 右クリックでメニュー")
        elif kind == "overlay":
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.hint.emit("ドラッグで時間を動かせます ／ 端をつまむと長さを変更 ／ 位置や大きさは右側で変えられます")
        elif kind == "chara":
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.hint.emit("キャラはクリックすると右側で名前・テロップの色・立ち絵・位置を変えられます")
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.hint.emit("BGM はクリックすると右側で音量などを変えられます")

    def leaveEvent(self, e):
        self.hint.emit("")

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            f = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
            self.pps = min(400.0, max(3.0, self.pps * f))
            self.relayout()
            e.accept()
        else:
            e.ignore()

    # ---- ファイルのドロップ ----
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        pos = e.position()
        self.files_dropped.emit(self.row_at(pos.y()), files, self.t_of(pos.x()))
        e.acceptProposedAction()
