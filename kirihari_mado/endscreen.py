"""終わりの画面（エンド画面）：最後に「おすすめ動画」「チャンネル登録」を置く場所つきの画面を付ける

YouTube Studio の「終了画面」で、動画とチャンネル登録ボタンをこの枠に合わせて置くと、きれいにそろう。
"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QVBoxLayout)

END_DIR = os.path.join(os.path.expanduser("~"), ".local", "share", "kirihari-mado", "end")


def boxes(W, H):
    """おすすめ動画の枠と、チャンネル登録の丸（YouTube の終了画面に合わせて置く場所）"""
    vw = W * 0.40
    vh = vw * 9 / 16
    video = QRectF((W - vw) / 2, H * 0.19, vw, vh)
    r = H * 0.095
    sub = QRectF(W / 2 - r, video.bottom() + H * 0.05, r * 2, r * 2)
    return video, sub


def make_image(W, H, bg: QImage | None, title, out_png, color="#ffd65c"):
    img = QImage(W, H, QImage.Format.Format_RGB32)
    img.fill(QColor("#14161c"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if bg is not None and not bg.isNull():
        # 小さくしてから大きくすると、ぼかしたようになる
        small = bg.scaled(max(8, W // 24), max(8, H // 24), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
        big = small.scaled(W, H, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation)
        p.drawImage((W - big.width()) // 2, (H - big.height()) // 2, big)
        p.fillRect(0, 0, W, H, QColor(0, 0, 0, 120))
    # 見出し
    f = QFont()
    f.setPixelSize(int(H * 0.075))
    f.setBold(True)
    p.setFont(f)
    path = QPainterPath()
    fm = p.fontMetrics()
    tw = fm.horizontalAdvance(title)
    path.addText((W - tw) / 2, H * 0.05 + fm.ascent(), f, title)
    p.setPen(QPen(QColor("#000000"), H * 0.012, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.drawPath(path)
    p.fillPath(path, QColor(color))
    # 枠
    video, sub = boxes(W, H)
    p.setPen(QPen(QColor(255, 255, 255, 200), max(2, H * 0.004), Qt.PenStyle.DashLine))
    p.setBrush(QColor(0, 0, 0, 90))
    p.drawRoundedRect(video, H * 0.015, H * 0.015)
    p.drawEllipse(sub)
    f2 = QFont()
    f2.setPixelSize(int(H * 0.032))
    f2.setBold(True)
    p.setFont(f2)
    p.setPen(QColor(255, 255, 255, 220))
    p.drawText(video, Qt.AlignmentFlag.AlignCenter, "▶ おすすめの動画")
    f3 = QFont()
    f3.setPixelSize(int(H * 0.024))
    f3.setBold(True)
    p.setFont(f3)
    p.drawText(sub, Qt.AlignmentFlag.AlignCenter, "チャンネル\n登録")
    p.end()
    os.makedirs(os.path.dirname(out_png), exist_ok=True)
    img.save(out_png)
    return out_png


class EndDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("🎬 終わりの画面 — きりはり窓")
        self.resize(560, 360)
        st = win.settings
        l = QVBoxLayout(self)
        note = QLabel("動画の最後に「おすすめの動画」と「チャンネル登録」を置く場所つきの画面を付けます。<br>"
                      "YouTube Studio の<b>「終了画面」</b>で、動画とチャンネル登録ボタンを、この枠に合わせて置いてください。"
                      "（終了画面は 5〜20 秒のときに使えます）")
        note.setWordWrap(True)
        l.addWidget(note)
        f = QFormLayout()
        self.title = QLineEdit(st.value("end/title", "見てくれてありがとう！"))
        self.length = QDoubleSpinBox()
        self.length.setRange(5.0, 20.0)
        self.length.setSuffix(" 秒")
        self.length.setValue(float(st.value("end/length", 15.0)))
        self.bg = QComboBox()
        self.bg.addItems(["最後の場面をぼかして使う", "暗い色"])
        self.bg.setCurrentIndex(int(st.value("end/bg", 0)))
        f.addRow("大きな文字", self.title)
        f.addRow("長さ", self.length)
        f.addRow("うしろの絵", self.bg)
        self.say = QCheckBox("キャラにひとこと言わせる（VOICEVOX）")
        self.say.setChecked(st.value("end/say", True, type=bool))
        self.who = QComboBox()
        for c in win.proj.casts:
            self.who.addItem(c.name)
        self.line = QLineEdit(st.value("end/line", "最後まで見てくれてありがとう！チャンネル登録もよろしくね！"))
        f.addRow("", self.say)
        f.addRow("話す人", self.who)
        f.addRow("セリフ", self.line)
        l.addLayout(f)
        if not win.proj.casts:
            self.say.setChecked(False)
            self.say.setEnabled(False)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("やめる")
        cancel.clicked.connect(lambda *_: self.reject())
        ok = QPushButton("🎬 最後に付ける")
        ok.setDefault(True)
        ok.clicked.connect(lambda *_: self.accept())
        row.addWidget(cancel)
        row.addWidget(ok)
        l.addLayout(row)

    def accept(self):
        st = self.win.settings
        st.setValue("end/title", self.title.text())
        st.setValue("end/length", self.length.value())
        st.setValue("end/bg", self.bg.currentIndex())
        st.setValue("end/say", self.say.isChecked())
        st.setValue("end/line", self.line.text())
        super().accept()


def last_scene_image(proj, workdir):
    """いちばん最後の映像の絵（QImage）"""
    if not proj.clips:
        return None
    c = proj.clips[-1]
    if c.kind == "image":
        return QImage(c.path)
    from .auto import last_frame
    png = os.path.join(workdir, f"end_bg_{int(time.time())}.png")
    if last_frame(c.path, max(0.0, c.out_s - 0.1), png):
        return QImage(png)
    return None
