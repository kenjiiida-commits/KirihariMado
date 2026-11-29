"""画面下のタイムライン（映像・声・テロップ・BGM の並びを表示）"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QFont
from PySide6.QtWidgets import QWidget

from .model import Project

ROWS = [("clip", "映像"), ("voice", "声"), ("telop", "テロップ"), ("bgm", "BGM")]
COLORS = {"clip": "#3d7bd9", "voice": "#3aa65a", "telop": "#d9902f", "bgm": "#8a5cc7"}
HEAD_W = 70
ROW_H = 34
RULER_H = 20


class Timeline(QWidget):
    clicked = Signal(str, int, float)   # 種類, 番号(-1=なし), 時刻
    moved = Signal()                    # 声・テロップをドラッグで動かした

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proj: Project | None = None
        self.pps = 40.0          # 1 秒あたりの幅
        self.cursor_t = 0.0
        self.sel = ("", -1)
        self._drag = None        # (kind, idx, grab_offset, start_before)
        self.setMinimumHeight(RULER_H + ROW_H * len(ROWS) + 6)
        self.setMouseTracking(True)

    def set_project(self, p: Project):
        self.proj = p
        self.relayout()

    def relayout(self):
        total = self.proj.total_length() if self.proj else 0
        self.setMinimumWidth(int(HEAD_W + (total + 10) * self.pps))
        self.update()

    def set_cursor(self, t: float):
        self.cursor_t = t
        self.update()

    def set_selection(self, kind: str, idx: int):
        self.sel = (kind, idx)
        self.update()

    def x_of(self, t: float) -> float:
        return HEAD_W + t * self.pps

    def t_of(self, x: float) -> float:
        return max(0.0, (x - HEAD_W) / self.pps)

    def _blocks(self):
        """(kind, idx, start, end, label) の一覧"""
        p = self.proj
        if not p:
            return
        t = 0.0
        for i, c in enumerate(p.clips):
            yield "clip", i, t, t + c.length, os.path.basename(c.path)
            t += c.length
        for i, v in enumerate(p.voices):
            yield "voice", i, v.start, v.end, v.text or os.path.basename(v.path)
        for i, tp in enumerate(p.telops):
            yield "telop", i, tp.start, tp.end, tp.text.replace("\n", " ")
        if p.bgm.path:
            yield "bgm", 0, 0.0, max(p.total_length(), 0.5), os.path.basename(p.bgm.path)

    def _lanes(self):
        """重なっている声・テロップを段に分ける: {(kind, idx): (段, 段数)}"""
        res = {}
        for kind, items in (("voice", [(v.start, v.end) for v in self.proj.voices]),
                            ("telop", [(t.start, t.end) for t in self.proj.telops])):
            ends: list[float] = []
            lane_of = {}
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
            for i, ln in lane_of.items():
                res[(kind, i)] = (min(ln, n - 1), n)
        return res

    def _rect(self, kind, idx, st, en, lanes) -> QRectF:
        y = self._row_y(kind) + 3
        h = ROW_H - 8
        if (kind, idx) in lanes:
            ln, n = lanes[(kind, idx)]
            h = (ROW_H - 8) / n
            y += ln * h
        return QRectF(self.x_of(st), y, max(3.0, (en - st) * self.pps - 1), h - (1 if h < ROW_H - 8 else 0))

    def _row_y(self, kind: str) -> int:
        for r, (k, _) in enumerate(ROWS):
            if k == kind:
                return RULER_H + r * ROW_H
        return 0

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#26282c"))
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, self.font().pointSizeF() - 1))
        p.setFont(small)
        # 目盛り
        p.setPen(QColor("#888"))
        step = 1 if self.pps >= 60 else 5 if self.pps >= 15 else 10 if self.pps >= 6 else 30
        total = self.width() / self.pps
        s = 0
        while s <= total:
            x = self.x_of(s)
            p.drawLine(int(x), RULER_H - 6, int(x), RULER_H)
            m, sec = divmod(s, 60)
            p.drawText(int(x) + 2, RULER_H - 7, f"{m}:{sec:02d}")
            s += step
        # 行
        for r, (k, name) in enumerate(ROWS):
            y = RULER_H + r * ROW_H
            p.fillRect(0, y, self.width(), ROW_H - 2, QColor("#2f3237"))
        # ブロック
        lanes = self._lanes() if self.proj else {}
        for kind, idx, st, en, label in self._blocks():
            r = self._rect(kind, idx, st, en, lanes)
            col = QColor(COLORS[kind])
            if self.sel == (kind, idx):
                p.setPen(QPen(QColor("#ffffff"), 2))
                col = col.lighter(130)
            else:
                p.setPen(QPen(col.darker(150), 1))
            p.setBrush(col)
            p.drawRoundedRect(r, 4, 4)
            p.setPen(QColor("#ffffff"))
            p.drawText(r.adjusted(4, 0, -2, 0), Qt.AlignmentFlag.AlignVCenter, label)
        # 見出し
        for r, (k, name) in enumerate(ROWS):
            y = RULER_H + r * ROW_H
            p.fillRect(0, y, HEAD_W - 4, ROW_H - 2, QColor("#1d1f22"))
            p.setPen(QColor("#ddd"))
            p.drawText(QRectF(6, y, HEAD_W - 10, ROW_H - 2), Qt.AlignmentFlag.AlignVCenter, name)
        # 再生位置
        x = self.x_of(self.cursor_t)
        p.setPen(QPen(QColor("#ff4d4d"), 2))
        p.drawLine(int(x), 0, int(x), self.height())
        p.end()

    def _hit(self, pos):
        lanes = self._lanes()
        for kind, idx, st, en, _ in reversed(list(self._blocks())):
            r = self._rect(kind, idx, st, en, lanes).adjusted(0, -1, 0, 1)
            if r.contains(pos):
                return kind, idx, st
        return None

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self.proj:
            return
        pos = e.position()
        t = self.t_of(pos.x())
        hit = self._hit(pos)
        if hit:
            kind, idx, st = hit
            self.sel = (kind, idx)
            if kind in ("voice", "telop"):
                self._drag = (kind, idx, t - st, st)
            self.clicked.emit(kind, idx, t)
        else:
            self.sel = ("", -1)
            self.clicked.emit("", -1, t)
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        hit = self._hit(pos) if not self._drag else None
        self.setCursor(Qt.CursorShape.SizeHorCursor if (self._drag or (hit and hit[0] in ("voice", "telop")))
                       else Qt.CursorShape.ArrowCursor)
        if not self._drag:
            return
        kind, idx, grab, _ = self._drag
        new_start = round(max(0.0, self.t_of(pos.x()) - grab), 2)
        if kind == "voice":
            v = self.proj.voices[idx]
            v.start = new_start
            self.proj.sync_linked_telops()
        else:
            tp = self.proj.telops[idx]
            if tp.voice_uid:      # 声とつながったテロップは声ごと動かす
                return
            d = tp.end - tp.start
            tp.start, tp.end = new_start, new_start + d
        self.update()

    def mouseReleaseEvent(self, e):
        if self._drag:
            kind, idx, _, before = self._drag
            self._drag = None
            cur = self.proj.voices[idx].start if kind == "voice" else self.proj.telops[idx].start
            if abs(cur - before) > 0.001:
                self.relayout()
                self.moved.emit()
