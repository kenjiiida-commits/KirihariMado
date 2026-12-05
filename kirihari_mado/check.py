"""書き出す前のおさらいチェック：よくある見落としを一覧にする"""
from __future__ import annotations

import os

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QImageReader
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout)

from .media import fmt_time
from .render import telop_image

WARN, INFO = "⚠", "💡"


def _cast_rect(ch, W, H):
    if not (ch.path and os.path.exists(ch.path)):
        return None
    sz = QImageReader(ch.path).size()
    if not sz.isValid() or sz.height() <= 0:
        return None
    h = int(H * ch.size)
    w = int(sz.width() * h / sz.height())
    mx = int(W * 0.02)
    x = {"left": mx, "center": (W - w) // 2}.get(ch.position, W - w - mx) + int(W * ch.dx)
    y = H - h + int(H * ch.dy)
    # 立ち絵の絵は左右に余白があることが多いので、まん中 6 割を「体」とみなす
    return QRect(x + int(w * 0.2), y, int(w * 0.6), h)


def _area(r):
    return max(0, r.width()) * max(0, r.height())


def find_issues(proj):
    """[(しるし, 文, 種類, 番号, 時刻)]"""
    W, H = proj.width, proj.height
    out = []
    screen = QRect(0, 0, W, H)

    # 1. 見つからないファイル
    for i, c in enumerate(proj.clips):
        if not os.path.exists(c.path):
            out.append((WARN, f"映像のファイルが見つかりません：{os.path.basename(c.path)}", "clip", i, None))
    for i, v in enumerate(proj.voices):
        if not os.path.exists(v.path):
            out.append((WARN, f"声のファイルが見つかりません：{v.text[:20] or os.path.basename(v.path)}",
                        "voice", i, v.start))
    if proj.bgm.path and not os.path.exists(proj.bgm.path):
        out.append((WARN, f"BGM のファイルが見つかりません：{os.path.basename(proj.bgm.path)}", "bgm", 0, None))
    for p in getattr(proj.bgm, "parts", None) or []:
        if p.get("path") and not os.path.exists(p["path"]):
            out.append((WARN, f"切り替える BGM のファイルが見つかりません：{os.path.basename(p['path'])}", "bgm", 0, None))

    # 2. 声の重なり
    vs = sorted(enumerate(proj.voices), key=lambda x: x[1].start)
    for (ia, a), (ib, b) in zip(vs, vs[1:]):
        if a.end > b.start + 0.05:
            out.append((WARN, f"{fmt_time(b.start)} 声が前の声と重なっています（「{b.text[:16]}」）。"
                              "「声」の「そろえて並べ直す」で直せます", "voice", ib, b.start))

    # 3. テロップ：画面からはみ出す・立ち絵と重なる・長すぎる・同時に重なる
    rects = []
    casts = [(c, _cast_rect(c, W, H)) for c in proj.casts]
    covered = {}
    for i, tp in enumerate(proj.telops):
        if not tp.text.strip():
            continue
        try:
            img, x, y = telop_image(tp, W, H)
        except Exception:  # noqa: BLE001
            continue
        r = QRect(int(x), int(y), img.width(), img.height())
        rects.append((i, tp, r))
        inter = r.intersected(screen)
        if _area(inter) < _area(r) * 0.9:
            out.append((WARN, f"{fmt_time(tp.start)} テロップが画面からはみ出しています（「{tp.text[:16]}」）",
                        "telop", i, tp.start))
        if img.height() > H * 0.3:
            out.append((INFO, f"{fmt_time(tp.start)} テロップが長くて画面の 3 割をこえています（「{tp.text[:16]}」）。"
                              "2 つに分けると読みやすくなります", "telop", i, tp.start))
        for ch, cr in casts:
            if cr is None:
                continue
            ov = _area(r.intersected(cr))
            if ov > _area(r) * 0.12:
                covered.setdefault(ch.name, []).append((i, tp))
    for name, lst in covered.items():
        i, tp = lst[0]
        out.append((WARN, f"テロップ {len(lst)} 個が立ち絵（{name}）に重なっています。"
                          "プレビューで立ち絵かテロップをつかんで動かせます", "telop", i, tp.start))
    for k, (i, a, ra) in enumerate(rects):
        for j, b, rb in rects[k + 1:]:
            if b.start >= a.end:
                continue
            if min(a.end, b.end) - max(a.start, b.start) > 0.2 and _area(ra.intersected(rb)) > 0:
                out.append((WARN, f"{fmt_time(b.start)} テロップ同士が重なっています（「{a.text[:10]}」と「{b.text[:10]}」）",
                            "telop", j, b.start))
                break

    # 4. 立ち絵が画面の外
    for ci, (ch, cr) in enumerate(casts):
        if cr is not None and _area(cr.intersected(screen)) < _area(cr) * 0.35:
            out.append((WARN, f"立ち絵（{ch.name}）がほとんど画面の外に出ています", "chara", ci, None))

    # 5. 映像より声が長い
    vl = proj.video_length()
    if proj.clips and proj.voices:
        last = max(v.end for v in proj.voices)
        if last > vl + 1.0:
            out.append((INFO, f"声（{fmt_time(last)} まで）が映像（{fmt_time(vl)} まで）より長いので、"
                              "最後は映像が止まった絵になります", None, -1, vl))

    # 6. クレジット
    seen = set()
    for ci, ch in enumerate(proj.casts):
        if ch.path and not (ch.credit or "").strip() and ch.name not in seen:
            seen.add(ch.name)
            out.append((WARN, f"立ち絵（{ch.name}）のクレジット（作者・入手先）が書かれていません", "chara", ci, None))
    if proj.bgm.path:
        from .bgmlib import credit_for
        if not ((proj.bgm.credit or "").strip() or credit_for(proj.bgm.path)):
            out.append((WARN, "BGM のクレジット（曲名・サイト）が分かりません。登録した BGM から選ぶと自動で入ります",
                        "bgm", 0, None))

    # 7. チャプター
    from .post import chapter_lines
    _, notes = chapter_lines(proj)
    for n in notes:
        if "足しました" in n:
            continue
        out.append((INFO, "チャプター：" + n, None, -1, None))

    # 8. 音
    if not proj.voices and not proj.bgm.path and not any(c.has_audio and c.volume > 0 for c in proj.clips):
        out.append((INFO, "音（声・BGM・映像の音）が入っていません", None, -1, None))
    return out


class ReviewDialog(QDialog):
    jump = Signal(str, int, object)     # 種類, 番号, 時刻

    def __init__(self, parent, issues, exporting=True):
        super().__init__(parent)
        self.setWindowTitle("📋 書き出す前のおさらい — きりはり窓")
        self.resize(720, 460)
        l = QVBoxLayout(self)
        nw = sum(1 for x in issues if x[0] == WARN)
        head = QLabel(f"<b>気になる所が {len(issues)} 個あります</b>（⚠ 直したほうがよい所 {nw} 個）。"
                      "<br>行をダブルクリックすると、その場所へ移動します。")
        l.addWidget(head)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        for mark, text, kind, idx, t in issues:
            it = QListWidgetItem(f"{mark} {text}")
            it.setData(Qt.ItemDataRole.UserRole, (kind, idx, t))
            self.list.addItem(it)
        self.list.itemDoubleClicked.connect(self._go)
        l.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addStretch()
        back = QPushButton("戻って直す")
        back.clicked.connect(lambda *_: self.reject())
        row.addWidget(back)
        if exporting:
            go = QPushButton("このまま書き出す")
            go.setDefault(True)
            go.clicked.connect(lambda *_: self.accept())
            row.addWidget(go)
        l.addLayout(row)

    def _go(self, it):
        kind, idx, t = it.data(Qt.ItemDataRole.UserRole)
        self.jump.emit(kind or "", idx, t)
        self.reject()
