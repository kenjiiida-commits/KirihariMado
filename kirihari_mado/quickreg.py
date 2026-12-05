"""立ち絵のかんたん登録：画像を落とすだけ。背景を自動で消し、キャラ名は名前から当てて、クレジットは前と同じものを選べる"""
from __future__ import annotations

import os
import re
import tempfile

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from .bgremove import has_transparent_edge, remove_bg
from . import library

# ファイル名 → キャラ名（ローマ字やよくある書き方）
NAME_HINTS = [
    (("ずんだもん", "zundamon", "zunda"), "ずんだもん"),
    (("めたん", "metan", "四国めたん"), "めたん"),
    (("つむぎ", "tsumugi", "春日部"), "春日部つむぎ"),
    (("ひまり", "himari", "冥鳴"), "冥鳴ひまり"),
    (("りつ", "ritsu", "波音"), "波音リツ"),
    (("はう", "hau", "雨晴"), "雨晴はう"),
    (("whitecul", "ホワイトカル"), "WhiteCUL"),
    (("少女",), "少女"),
]
OPEN_WORDS = ("open", "口開", "口あけ", "くちあけ", "開け", "あけ", "_o.", "-o.", "mouth_open", "kuchi")


def guess_name(path, known=()):
    base = os.path.basename(path).lower()
    for n in sorted(known, key=len, reverse=True):     # 今のキャラ・登録済みの名前を優先
        if n and n.lower() in base:
            return n
    for keys, name in NAME_HINTS:
        if any(k.lower() in base for k in keys):
            return name
    return ""


def is_open_mouth(path):
    b = os.path.basename(path).lower()
    return any(w in b for w in OPEN_WORDS)


def checker_pixmap(img, w=150, h=200):
    """透明なところが分かるように、市松模様の上に絵を置く"""
    pm = QPixmap(w, h)
    pm.fill(QColor("#ffffff"))
    p = QPainter(pm)
    for y in range(0, h, 10):
        for x in range(0, w, 10):
            if (x // 10 + y // 10) % 2:
                p.fillRect(x, y, 10, 10, QColor("#d8d8d8"))
    if not img.isNull():
        s = img.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        p.drawImage((w - s.width()) // 2, (h - s.height()) // 2, s)
    p.end()
    return pm


def past_credits():
    seen = []
    for e in reversed(library.load()):
        c = (e.get("credit") or "").strip()
        if c and c not in seen:
            seen.append(c)
    return seen


class _Row:
    def __init__(self, path):
        self.rig = None             # 1 枚の絵から作った口パク・まばたき
        self.path = path
        self.orig = QImage(path)
        self.clean = None           # 背景を消した絵
        self.needs_bg = not self.orig.isNull() and not has_transparent_edge(self.orig)


class QuickRegisterDialog(QDialog):
    """画像（1 枚でも何枚でも）を立ち絵として登録する"""

    def __init__(self, win, files, chara="", use_now=True, parent=None, rigs=None):
        super().__init__(parent or win)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.win = win
        self.entries = []
        self.setWindowTitle("📥 立ち絵のかんたん登録 — きりはり窓")
        self.resize(760, 560)
        self.rows = [_Row(f) for f in files if not QImage(f).isNull()]
        for r in self.rows:                 # PSD から作った立ち絵：口パク・まばたきはもうできている
            if rigs and r.path in rigs:
                r.rig = rigs[r.path]
                r.needs_bg = False
        known = [c.name for c in win.proj.casts] + [e.get("chara", "") for e in library.load()]
        lay = QVBoxLayout(self)
        head = QLabel("<b>画像を立ち絵として登録します。</b> 背景は自動で消します。キャラ名を確かめて「登録する」を押すだけです。")
        head.setWordWrap(True)
        lay.addWidget(head)

        # 口を閉じた絵・開けた絵の 2 枚 1 組
        self.pair = QCheckBox("2 枚で 1 組にする（口を閉じた絵 と 口を開けた絵）")
        self.pair.setVisible(len(self.rows) == 2)
        if len(self.rows) == 2:
            a, b = self.rows
            if is_open_mouth(a.path) and not is_open_mouth(b.path):
                self.rows = [b, a]
            self.pair.setChecked(is_open_mouth(a.path) or is_open_mouth(b.path)
                                 or guess_name(a.path, known) == guess_name(b.path, known) != "")
        self.pair.toggled.connect(lambda *_: self.relayout())
        lay.addWidget(self.pair)

        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.inner = QWidget()
        self.grid = QGridLayout(self.inner)
        self.area.setWidget(self.inner)
        lay.addWidget(self.area, 1)

        self.auto_bg = QCheckBox("背景を自動で消す（もとから透明な絵はそのまま）")
        self.auto_bg.setChecked(True)
        self.auto_bg.toggled.connect(lambda *_: self.refresh_thumbs())
        lay.addWidget(self.auto_bg)

        f = QHBoxLayout()
        f.addWidget(QLabel("クレジット"))
        self.credit = QComboBox()
        self.credit.setEditable(True)
        self.credit.addItems(past_credits())
        self.credit.lineEdit().setPlaceholderText("例：立ち絵：○○さん　／　自作（生成AI）")
        f.addWidget(self.credit, 1)
        lay.addLayout(f)
        u = QHBoxLayout()
        u.addWidget(QLabel("入手先の URL"))
        self.url = QLineEdit()
        self.url.setPlaceholderText("なければ空で OK")
        u.addWidget(self.url, 1)
        lay.addLayout(u)
        self.use_now = QCheckBox("今の動画のキャラにも使う")
        self.use_now.setChecked(use_now)
        lay.addWidget(self.use_now)

        bb = QHBoxLayout()
        bb.addStretch()
        cancel = QPushButton("やめる")
        cancel.clicked.connect(lambda *_: self.reject())
        ok = QPushButton("📚 登録する")
        ok.setDefault(True)
        ok.setStyleSheet("QPushButton{background:#2b7de9; color:white; font-weight:bold; padding:6px 16px;}")
        ok.clicked.connect(lambda *_: self.do_register())
        bb.addWidget(cancel)
        bb.addWidget(ok)
        lay.addLayout(bb)

        self.names = []
        self.thumbs = []
        self._known = known
        self._chara = chara
        self.make_clean()
        self.relayout()

    # ---- 背景を消す ----
    def make_clean(self):
        from .busy import call
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for r in self.rows:
                if r.needs_bg and r.clean is None:
                    r.clean = call(remove_bg, r.orig, 40, False)
        finally:
            QApplication.restoreOverrideCursor()

    def image_of(self, r):
        return r.clean if (self.auto_bg.isChecked() and r.needs_bg and r.clean is not None) else r.orig

    def refresh_thumbs(self):
        for r, lab in self.thumbs:
            lab.setPixmap(checker_pixmap(self.image_of(r)))

    def fine_tune(self, r):
        """背景の消し方を細かく決める（いつもの「背景を透明にする」の画面）"""
        from .main import BgRemoveDialog
        d = BgRemoveDialog(self, r.path)
        if d.exec() == QDialog.DialogCode.Accepted and d.result is not None:
            r.clean = d.result
            r.needs_bg = True
            self.auto_bg.setChecked(True)
            self.refresh_thumbs()

    # ---- 目と口パク ----
    def make_rig(self, r):
        from .rig import build_rig
        png = self._save_png(r, keep=True)
        res = build_rig(self, png, (r.rig or {}).get("rig"), (r.rig or {}).get("blink", True),
                        (r.rig or {}).get("blink_every", 4.0))
        if res is not None:
            if res.get("path"):            # PSD から作り直した：ふだんの顔の絵も新しくなる
                r.path = res.pop("path")
                r.orig = QImage(r.path)
                r.clean = None
            r.rig = res
            self.relayout()
            if hasattr(self, "refresh_thumbs"):
                self.refresh_thumbs()

    # ---- 並べる ----
    def groups(self):
        """登録する組 [(閉じた絵の行, 開けた絵の行 or None)]"""
        if self.pair.isChecked() and len(self.rows) == 2:
            return [(self.rows[0], self.rows[1])]
        return [(r, None) for r in self.rows]

    def relayout(self):
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.names, self.thumbs = [], []
        charas = list(dict.fromkeys([n for n in self._known if n] + [n for _, n in NAME_HINTS]))
        for gi, (a, b) in enumerate(self.groups()):
            col = 0
            for r, cap in ((a, "口を閉じた絵" if b else ""), (b, "口を開けた絵")):
                if r is None:
                    continue
                box = QVBoxLayout()
                lab = QLabel()
                lab.setFrameShape(QFrame.Shape.StyledPanel)
                lab.setPixmap(checker_pixmap(self.image_of(r)))
                self.thumbs.append((r, lab))
                w = QWidget()
                v = QVBoxLayout(w)
                v.setContentsMargins(0, 0, 0, 0)
                v.addWidget(lab)
                t = QLabel((cap + "\n" if cap else "") + os.path.basename(r.path))
                t.setWordWrap(True)
                t.setStyleSheet("color:#888;")
                v.addWidget(t)
                fb = QPushButton("背景の消し方を調整…")
                fb.clicked.connect(lambda *_, rr=r: self.fine_tune(rr))
                v.addWidget(fb)
                self.grid.addWidget(w, gi, col)
                col += 1
            nb = QVBoxLayout()
            wn = QWidget()
            vv = QVBoxLayout(wn)
            vv.addWidget(QLabel("キャラ名（台本の「名前：」と同じに）"))
            cb = QComboBox()
            cb.setEditable(True)
            cb.addItems(charas)
            guess = self._chara or guess_name(a.path, self._known)
            cb.setCurrentText(guess)
            if not guess:
                cb.lineEdit().setPlaceholderText("例：ずんだもん")
                cb.setCurrentText("")
            vv.addWidget(cb)
            rb = QPushButton("👄 目と口パクを作る（1 枚の絵から）" if a.rig is None else "👄 目と口パクを作り直す")
            rb.setToolTip("絵の目と口をマウスで囲むと、口パクとまばたきの絵を自動で作ります")
            rb.clicked.connect(lambda *_, rr=a: self.make_rig(rr))
            vv.addWidget(rb)
            st = QLabel("✅ 口パク・まばたきあり" if a.rig else
                        ("口パク：口を開けた絵を使います" if b is not None else
                         "口パクの絵がないときは、ぴょこぴょこ動きます"))
            st.setStyleSheet("color:#2e7d32;" if a.rig else "color:#888;")
            vv.addWidget(st)
            vv.addStretch()
            self.names.append(cb)
            self.grid.addWidget(wn, gi, 2)
        self.grid.setColumnStretch(2, 1)

    # ---- 登録 ----
    def _save_png(self, r, keep=False):
        img = self.image_of(r)
        if img is r.orig:
            return r.path
        fd, out = tempfile.mkstemp(suffix=".png", prefix="kirihari_rig_" if keep else "kirihari_tachie_")
        os.close(fd)
        img.save(out, "PNG")
        return out

    def do_register(self):
        groups = self.groups()
        names = [cb.currentText().strip() for cb in self.names]
        if any(not n for n in names):
            QMessageBox.information(self, "立ち絵の登録", "キャラ名を入れてください（例：ずんだもん）。")
            return
        credit = self.credit.currentText().strip()
        if not credit:
            r = QMessageBox.question(self, "立ち絵の登録", "クレジットが空です。このまま登録しますか？\n"
                                     "（自分で作った絵なら「自作」などと書いておくと安心です）")
            if r != QMessageBox.StandardButton.Yes:
                return
        for (a, b), name in zip(groups, names):
            pa = self._save_png(a)
            pb = self._save_png(b) if b is not None else ""
            stem = os.path.splitext(os.path.basename(a.path))[0]
            label = name if re.search(re.escape(name), stem) else f"{name}（{stem[:16]}）"
            e = library.add(name, label, pa, pb, credit, self.url.text().strip())
            if a.rig:                                 # 作った口パク・まばたきも、いっしょに覚えておく
                library.update(e["id"], **a.rig)
                e.update(a.rig)
            self.entries.append(e)
            for p in (pa, pb):
                if p and os.path.basename(p).startswith("kirihari_tachie_"):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        self.accept()
