"""YouTube のサムネイル（1280×720）を作る"""
from __future__ import annotations

import math
import os
import subprocess
from dataclasses import asdict

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen,
                           QPixmap, QTransform)
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
                               QScrollArea, QSlider, QVBoxLayout, QWidget, QLineEdit)

from .busy import run as busy_run
from .model import Thumb
from .render import FONT_FAMILIES

TW, TH = 1280, 720

PRESETS = {
    "黄色ドン": dict(color1="#ffe600", outline1="#000000", outer1="#ffffff", color2="#ffffff", band2="#e53935"),
    "シンプル白": dict(color1="#ffffff", outline1="#000000", outer1="#000000", color2="#ffffff", band2="#222222"),
    "赤い文字": dict(color1="#ff3030", outline1="#ffffff", outer1="#000000", color2="#000000", band2="#ffe600"),
    "青ポップ": dict(color1="#ffffff", outline1="#1e5eff", outer1="#ffffff", color2="#ffffff", band2="#1e5eff"),
}


def _font(px, black=True):
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPixelSize(max(8, int(px)))
    f.setWeight(QFont.Weight.Black if black else QFont.Weight.Bold)
    return f


def _cover(img: QImage, w, h) -> QImage:
    """はみ出す分を切って、画面いっぱいに"""
    s = img.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    return s.copy((s.width() - w) // 2, (s.height() - h) // 2, w, h)


def _silhouette(img: QImage, color) -> QImage:
    out = QImage(img.size(), QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.drawImage(0, 0, img)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(out.rect(), QColor(color))
    p.end()
    return out


def render_thumb(t: Thumb, chara_path: str = "") -> QImage:
    img = QImage(TW, TH, QImage.Format.Format_RGB32)
    img.fill(QColor("#1b2a3a"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    # 背景
    if t.bg and os.path.exists(t.bg):
        bg = QImage(t.bg)
        if not bg.isNull():
            p.drawImage(0, 0, _cover(bg, TW, TH))
    if t.darken > 0:
        p.fillRect(img.rect(), QColor(0, 0, 0, int(255 * t.darken / 100)))

    # 立ち絵
    x0, x1 = 40.0, TW - 40.0
    cpath = t.chara_path or chara_path
    if t.show_chara and cpath and os.path.exists(cpath):
        ch = QImage(cpath)
        if not ch.isNull():
            ch = ch.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            ch = ch.scaledToHeight(int(TH * t.chara_size), Qt.TransformationMode.SmoothTransformation)
            if t.chara_flip:
                ch = ch.transformed(QTransform().scale(-1, 1))
            cw, chh = ch.width(), ch.height()
            cx = TW - cw * 0.95 if t.chara_side == "right" else -cw * 0.05
            cy = TH - chh * 0.97
            if t.chara_border:
                sil = _silhouette(ch, "#ffffff")
                r = max(4, TH // 90)
                for k in range(16):
                    a = 2 * math.pi * k / 16
                    p.drawImage(QPointF(cx + r * math.cos(a), cy + r * math.sin(a)), sil)
            p.drawImage(QPointF(cx, cy), ch)
            if t.chara_side == "right":
                x1 = min(x1, cx + cw * 0.15)
            else:
                x0 = max(x0, cx + cw * 0.85)
    avail = max(300.0, x1 - x0)

    # 小さい文字（帯）
    band_h = 0
    if t.text2.strip():
        f2 = _font(58, black=False)
        fm2 = QFontMetricsF(f2)
        tw2 = fm2.horizontalAdvance(t.text2)
        pad = 18
        bw, band_h = tw2 + pad * 2, fm2.height() + pad
        bx = 30
        by = 30 if t.vpos2 == "top" else TH - 30 - band_h
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.band2))
        p.drawRoundedRect(QRectF(bx, by, bw, band_h), 10, 10)
        p.setFont(f2)
        p.setPen(QColor(t.color2))
        p.drawText(QRectF(bx, by, bw, band_h), Qt.AlignmentFlag.AlignCenter, t.text2)

    # 大きい文字
    lines = [l for l in t.text1.split("\n")] if t.text1.strip() else []
    if lines:
        size = float(t.size1)
        while size > 30:
            fm = QFontMetricsF(_font(size))
            lw = max(fm.horizontalAdvance(l) for l in lines) + size * 0.35
            lh = fm.height() * 0.98
            if lw <= avail and lh * len(lines) <= TH * 0.62:
                break
            size *= 0.94
        f1 = _font(size)
        fm = QFontMetricsF(f1)
        lh = fm.height() * 0.98
        total = lh * len(lines)
        top_room = 30 + band_h + 10 if (t.text2.strip() and t.vpos2 == "top") else 30
        bottom_room = 30 + band_h + 10 if (t.text2.strip() and t.vpos2 == "bottom") else 30
        if t.vpos1 == "top":
            y = top_room
        elif t.vpos1 == "center":
            y = (TH - total) / 2
        else:
            y = TH - bottom_room - total
        path = QPainterPath()
        for i, line in enumerate(lines):
            w = fm.horizontalAdvance(line)
            if t.halign1 == "left":
                x = x0 + size * 0.2
            elif t.halign1 == "right":
                x = x1 - w - size * 0.2
            else:
                x = x0 + (avail - w) / 2
            path.addText(QPointF(x, y + lh * i + fm.ascent()), f1, line)
        # 影 → 外側のふち → 内側のふち → 文字
        p.save()
        p.translate(size * 0.05, size * 0.07)
        p.fillPath(path.simplified(), QColor(0, 0, 0, 110))
        p.restore()
        for col, wd in ((t.outer1, size * 0.34), (t.outline1, size * 0.20)):
            pen = QPen(QColor(col), wd)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.strokePath(path, pen)
        p.fillPath(path, QColor(t.color1))
    p.end()
    return img


def kazari_cmd():
    """サムネ専用ソフト「かざり窓」の起動コマンド。入っていなければ None。"""
    import shutil
    return shutil.which("kazari-mado")


def grab_frame(proj, t_sec, out_png) -> bool:
    """タイムラインの t_sec の場面を画像にする"""
    acc = 0.0
    for c in proj.clips:
        if t_sec < acc + c.length or c is proj.clips[-1]:
            local = min(max(0.0, t_sec - acc), c.length - 0.04)
            if c.kind == "image":
                img = QImage(c.path)
                return not img.isNull() and img.save(out_png)
            r = busy_run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-ss", f"{c.in_s + local:.3f}", "-i", c.path,
                                "-frames:v", "1", out_png], capture_output=True)
            return r.returncode == 0 and os.path.exists(out_png)
        acc += c.length
    return False


class ThumbnailDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("サムネイルを作る（YouTube 用 1280×720）")
        self.t = Thumb(**asdict(win.proj.thumb))
        self._loading = False
        self.resize(1260, 720)

        self.view = QLabel()
        self.view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view.setMinimumSize(640, 360)
        self.view.setStyleSheet("background:#111;")

        side = QWidget()
        sl = QVBoxLayout(side)
        # 色のセット
        g0 = QGroupBox("色のセット")
        g0l = QHBoxLayout(g0)
        for name in PRESETS:
            b = QPushButton(name)
            b.clicked.connect(lambda _=False, n=name: self.apply_preset(n))
            g0l.addWidget(b)
        sl.addWidget(g0)
        # 背景
        g1 = QGroupBox("背景")
        f1 = QFormLayout(g1)
        br = QHBoxLayout()
        b1 = QPushButton("🎬 今の再生位置の場面")
        b1.clicked.connect(self.bg_from_frame)
        b2 = QPushButton("🖼 画像を選ぶ")
        b2.clicked.connect(self.bg_from_file)
        br.addWidget(b1)
        br.addWidget(b2)
        f1.addRow(br)
        self.darken = QSlider(Qt.Orientation.Horizontal)
        self.darken.setRange(0, 70)
        f1.addRow("少し暗くする", self.darken)
        sl.addWidget(g1)
        # 大きい文字
        g2 = QGroupBox("大きい文字（目立たせたい言葉）")
        f2 = QFormLayout(g2)
        self.text1 = QPlainTextEdit()
        self.text1.setFixedHeight(64)
        self.text1.setPlaceholderText("例：Windowsから来た人へ\n（改行できます）")
        self.size1 = QSlider(Qt.Orientation.Horizontal)
        self.size1.setRange(60, 260)
        self.vpos1 = QComboBox()
        self.vpos1.addItems(["下", "真ん中", "上"])
        self.halign1 = QComboBox()
        self.halign1.addItems(["真ん中", "左寄せ", "右寄せ"])
        cr = QHBoxLayout()
        self.c1 = QPushButton()
        self.o1 = QPushButton()
        self.oo1 = QPushButton()
        for b, key, lab in ((self.c1, "color1", "文字"), (self.o1, "outline1", "ふち"), (self.oo1, "outer1", "外ふち")):
            b.clicked.connect(lambda _=False, k=key: self.pick(k))
            cr.addWidget(QLabel(lab))
            cr.addWidget(b)
        f2.addRow(self.text1)
        f2.addRow("大きさ", self.size1)
        pr = QHBoxLayout()
        pr.addWidget(self.vpos1)
        pr.addWidget(self.halign1)
        f2.addRow("場所", pr)
        f2.addRow("色", cr)
        sl.addWidget(g2)
        # 小さい文字
        g3 = QGroupBox("小さい文字（帯）")
        f3 = QFormLayout(g3)
        self.text2 = QLineEdit()
        self.text2.setPlaceholderText("例：Ubuntu初心者向け")
        self.vpos2 = QComboBox()
        self.vpos2.addItems(["左上", "左下"])
        c2r = QHBoxLayout()
        self.c2 = QPushButton()
        self.b2 = QPushButton()
        for b, key, lab in ((self.c2, "color2", "文字"), (self.b2, "band2", "帯")):
            b.clicked.connect(lambda _=False, k=key: self.pick(k))
            c2r.addWidget(QLabel(lab))
            c2r.addWidget(b)
        f3.addRow(self.text2)
        f3.addRow("場所", self.vpos2)
        f3.addRow("色", c2r)
        sl.addWidget(g3)
        # 立ち絵
        g4 = QGroupBox("立ち絵")
        f4 = QFormLayout(g4)
        self.show_chara = QCheckBox("立ち絵を出す")
        self.chara_border = QCheckBox("白いふちを付ける")
        self.chara_side = QComboBox()
        self.chara_side.addItems(["右", "左"])
        self.chara_size = QSlider(Qt.Orientation.Horizontal)
        self.chara_size.setRange(40, 130)
        self.chara_flip = QCheckBox("左右反転")
        crow = QHBoxLayout()
        crow.addWidget(self.show_chara)
        crow.addWidget(self.chara_border)
        crow.addWidget(self.chara_flip)
        f4.addRow(crow)
        f4.addRow("場所", self.chara_side)
        f4.addRow("大きさ", self.chara_size)
        orow = QHBoxLayout()
        self.chara_label = QLabel()
        self.chara_label.setWordWrap(True)
        bo = QPushButton("別の絵にする")
        bo.clicked.connect(self.pick_chara)
        bd = QPushButton("動画と同じ絵")
        bd.clicked.connect(lambda: self.set_val("chara_path", ""))
        orow.addWidget(self.chara_label, 1)
        orow.addWidget(bo)
        orow.addWidget(bd)
        f4.addRow("絵", orow)
        sl.addWidget(g4)
        sl.addStretch()
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(side)
        sc.setMinimumWidth(470)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        save = QPushButton("💾 サムネイルを保存（JPG）")
        save.setStyleSheet("QPushButton{background:#2b7de9; color:white; font-weight:bold; padding:8px 18px;"
                           " border-radius:4px;}")
        save.clicked.connect(self.save)
        close = QPushButton("閉じる")
        close.clicked.connect(self.accept)
        left = QVBoxLayout()
        left.addWidget(self.view, 1)
        tip = QLabel("サムネイルはスマホでは小さく表示されます。大きい文字は短く（10文字くらいまで）がおすすめです。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#888;")
        left.addWidget(tip)
        brow = QHBoxLayout()
        if kazari_cmd():                    # かざり窓が入っていれば、もっと凝ったサムネをそちらで作れる
            kz = QPushButton("🎨 かざり窓で仕上げる")
            kz.setToolTip("今の背景・大きな文字・立ち絵を、サムネ専用ソフト「かざり窓」に渡して開きます")
            kz.clicked.connect(self.send_to_kazari)
            brow.addWidget(kz)
        brow.addStretch()
        brow.addWidget(close)
        brow.addWidget(save)
        left.addLayout(brow)
        main = QHBoxLayout(self)
        main.addLayout(left, 1)
        main.addWidget(sc)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self.redraw)
        for w in (self.darken, self.size1, self.chara_size):
            w.valueChanged.connect(self.from_widgets)
        for w in (self.vpos1, self.halign1, self.vpos2, self.chara_side):
            w.currentIndexChanged.connect(self.from_widgets)
        for w in (self.show_chara, self.chara_border, self.chara_flip):
            w.toggled.connect(self.from_widgets)
        self.text1.textChanged.connect(self.from_widgets)
        self.text2.textChanged.connect(self.from_widgets)

        if not self.t.bg:  # 最初は今の場面を背景に
            self.bg_from_frame(quiet=True)
        if not self.t.text1:
            self.t.text1 = os.path.splitext(os.path.basename(win.path))[0] if win.path else "ここに大きな文字"
        self.to_widgets()
        self.redraw()

    # ---- 値のやりとり ----
    def to_widgets(self):
        self._loading = True
        t = self.t
        self.darken.setValue(t.darken)
        self.text1.setPlainText(t.text1)
        self.size1.setValue(t.size1)
        self.vpos1.setCurrentIndex(["bottom", "center", "top"].index(t.vpos1))
        self.halign1.setCurrentIndex(["center", "left", "right"].index(t.halign1))
        self.text2.setText(t.text2)
        self.vpos2.setCurrentIndex(["top", "bottom"].index(t.vpos2))
        self.show_chara.setChecked(t.show_chara)
        self.chara_border.setChecked(t.chara_border)
        self.chara_flip.setChecked(t.chara_flip)
        self.chara_side.setCurrentIndex(["right", "left"].index(t.chara_side))
        self.chara_size.setValue(int(t.chara_size * 100))
        for b, k in ((self.c1, "color1"), (self.o1, "outline1"), (self.oo1, "outer1"),
                     (self.c2, "color2"), (self.b2, "band2")):
            col = getattr(t, k)
            fg = "#000" if QColor(col).lightness() > 128 else "#fff"
            b.setText(col)
            b.setStyleSheet(f"background:{col}; color:{fg}; padding:3px 8px;")
        cp = t.chara_path or self.win.proj.main_chara_path
        self.chara_label.setText(os.path.basename(cp) if cp else "（立ち絵がありません）")
        self._loading = False

    def from_widgets(self):
        if self._loading:
            return
        t = self.t
        t.darken = self.darken.value()
        t.text1 = self.text1.toPlainText()
        t.size1 = self.size1.value()
        t.vpos1 = ["bottom", "center", "top"][self.vpos1.currentIndex()]
        t.halign1 = ["center", "left", "right"][self.halign1.currentIndex()]
        t.text2 = self.text2.text()
        t.vpos2 = ["top", "bottom"][self.vpos2.currentIndex()]
        t.show_chara = self.show_chara.isChecked()
        t.chara_border = self.chara_border.isChecked()
        t.chara_flip = self.chara_flip.isChecked()
        t.chara_side = ["right", "left"][self.chara_side.currentIndex()]
        t.chara_size = self.chara_size.value() / 100
        self.timer.start()

    def set_val(self, key, val):
        setattr(self.t, key, val)
        self.to_widgets()
        self.redraw()

    def apply_preset(self, name):
        for k, v in PRESETS[name].items():
            setattr(self.t, k, v)
        self.to_widgets()
        self.redraw()

    def pick(self, key):
        c = QColorDialog.getColor(QColor(getattr(self.t, key)), self, "色を選ぶ")
        if c.isValid():
            self.set_val(key, c.name())

    def pick_chara(self):
        path, _ = QFileDialog.getOpenFileName(self, "サムネイル用の立ち絵を選ぶ", self.win._last_dir("chara"),
                                              "画像 (*.png *.webp *.jpg *.jpeg)")
        if path:
            res = self.win.make_transparent(path, None, ask=True, parent=self)
            if res:
                self.set_val("chara_path", res[0])

    def bg_from_frame(self, quiet=False):
        P = self.win.proj
        if not P.clips:
            if not quiet:
                QMessageBox.information(self, "サムネイル", "まだ動画・画像が入っていません。")
            return
        d = os.path.join(os.path.expanduser("~/.local/share/kirihari-mado"), "frames")
        os.makedirs(d, exist_ok=True)
        out = os.path.join(d, f"frame_{int(self.win.engine.t * 1000)}_{os.getpid()}.png")
        if grab_frame(P, self.win.engine.t, out):
            self.set_val("bg", out)
        elif not quiet:
            QMessageBox.warning(self, "サムネイル", "場面を取り出せませんでした。")

    def bg_from_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "背景の画像を選ぶ", self.win._last_dir("clip"),
                                              "画像 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.set_val("bg", path)

    # ---- 表示と保存 ----
    def redraw(self):
        self.img = render_thumb(self.t, self.win.proj.main_chara_path)
        pm = QPixmap.fromImage(self.img).scaled(self.view.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation)
        self.view.setPixmap(pm)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "img"):
            self.redraw()

    def save(self):
        base = os.path.splitext(os.path.basename(self.win.path))[0] if self.win.path else "動画"
        start = self.win.settings.value("dir/export", os.path.expanduser("~"))
        out, _ = QFileDialog.getSaveFileName(self, "サムネイルの保存先", os.path.join(start, base + "_サムネイル.jpg"),
                                             "JPG 画像 (*.jpg)")
        if not out:
            return
        if not out.lower().endswith((".jpg", ".jpeg")):
            out += ".jpg"
        img = render_thumb(self.t, self.win.proj.main_chara_path)
        for q in (92, 85, 75, 65):          # YouTube は 2MB まで
            img.save(out, "JPG", q)
            if os.path.getsize(out) < 2_000_000:
                break
        self.win.proj.post["thumb_file"] = out    # 投稿パックで使う
        self.commit()
        QMessageBox.information(self, "サムネイル", f"保存しました！\n{out}\n\nYouTube Studio の「サムネイルをアップロード」で使えます。")

    def send_to_kazari(self):
        """背景・大きな文字・小さな文字・立ち絵を、かざり窓に渡して開く。"""
        from PySide6.QtCore import QProcess
        t = self.t
        args = []
        if t.bg and os.path.exists(t.bg):
            args += ["--background", t.bg]
        if t.text1.strip():
            args += ["--title", t.text1.strip()]
        if t.text2.strip():
            args += ["--subtitle", t.text2.strip()]
        chara = t.chara_path or self.win.proj.main_chara_path
        if t.show_chara and chara and os.path.exists(chara):
            args += ["--chara", chara]
        if self.win.path:                   # サムネは動画のプロジェクトと同じフォルダに書き出す
            args += ["--save-dir", os.path.dirname(os.path.abspath(self.win.path)),
                     "--name", os.path.splitext(os.path.basename(self.win.path))[0] + "_サムネイル"]
        self.commit()
        cmd = kazari_cmd()
        if not cmd or not QProcess.startDetached(cmd, args):
            QMessageBox.warning(self, "サムネイル", "かざり窓を起動できませんでした。")

    def commit(self):
        """設定をプロジェクトに残す（次に開いたとき同じ状態から）"""
        if asdict(self.t) != asdict(self.win.proj.thumb):
            self.win.push_undo()
            self.win.proj.thumb = Thumb(**asdict(self.t))
            self.win.after_change()

    def accept(self):
        self.commit()
        super().accept()

    def reject(self):
        self.commit()
        super().reject()
