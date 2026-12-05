"""1 枚の絵から口パク・まばたき：目と口を囲むだけで、段階的に変わる絵を作る"""
from __future__ import annotations

import hashlib
import math
import os

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                               QLabel, QMessageBox, QPushButton, QSlider, QVBoxLayout, QWidget)

from .analysis import ENV_RATE

RIG_ROOT = os.path.expanduser("~/.local/share/kirihari-mado/rig")
PARTS = [("le", "① 左の目", "#2196f3"), ("re", "② 右の目", "#2196f3"), ("m", "③ 口", "#e53935")]


# ---------------------------------------------------------------------
# 絵を作る
# ---------------------------------------------------------------------
def _arr(img: QImage):
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    # img はこの関数を出ると消えるので、中身を必ず写しておく（写さないと落ちる）
    buf = np.frombuffer(img.constBits(), np.uint8, count=h * bpl).reshape(h, bpl)
    return buf[:, :w * 4].reshape(h, w, 4).copy()


def _border_color(a, r, pad=3):
    """四角のまわりの色（肌の色）"""
    x, y, w, h = [int(v) for v in r]
    H, W = a.shape[:2]
    x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(W - 1, x + w + pad), min(H - 1, y + h + pad)
    ring = np.concatenate([a[y0, x0:x1], a[y1, x0:x1], a[y0:y1, x0], a[y0:y1, x1]])
    ring = ring[ring[:, 3] > 200]
    if len(ring) == 0:
        return QColor("#ffe0c8")
    c = np.median(ring[:, :3], axis=0)
    return QColor(int(c[0]), int(c[1]), int(c[2]))


def _dark_color(a, r):
    """四角の中のいちばん暗い色（まつげ・線の色）"""
    x, y, w, h = [int(v) for v in r]
    sub = a[max(0, y):y + h, max(0, x):x + w].reshape(-1, 4)
    sub = sub[sub[:, 3] > 200]
    if len(sub) == 0:
        return QColor("#3a2a2a")
    lum = sub[:, :3].astype(int).sum(axis=1)
    k = max(1, len(lum) // 20)
    c = sub[np.argsort(lum)[:k], :3].mean(axis=0)
    return QColor(int(c[0]), int(c[1]), int(c[2]))


def _fill_skin(p, r, color, top_frac=1.0):
    """四角の中（上から top_frac の所まで）を肌の色でぬる。ふちはやわらかく"""
    x, y, w, h = r
    path = QPainterPath()
    path.addRoundedRect(QRectF(x - w * 0.04, y - h * 0.08, w * 1.08, h * top_frac + h * 0.08), w * 0.25, h * 0.3)
    p.fillPath(path, color)


def make_frames(src_path, rects, outdir, mouth_color="#7a1f2e", lid=True, progress=None):
    """口 3 段階 × 目 3 段階 = 9 枚の絵を作る → {(口, 目): ファイル}"""
    base = QImage(src_path)
    if base.isNull():
        raise ValueError("絵を読み込めませんでした")
    imgs = render_frames(base, rects, mouth_color)
    os.makedirs(outdir, exist_ok=True)
    out = {}
    for key, img in imgs.items():
        f = os.path.join(outdir, f"m{key[0]}_e{key[1]}.png")
        # 圧縮を弱めにして速く保存する（強い圧縮は大きな絵だと何秒もかかる）
        if not img.save(f, "PNG", 95):
            raise ValueError(f"保存できませんでした：{f}")
        out[key] = f
        if progress:
            progress(len(out))
    return out


def render_frames(base: QImage, rects, mouth_color="#7a1f2e", scale=1.0):
    """9 枚の絵をメモリの上だけで作る → {(口, 目): QImage}。scale < 1 なら縮小して作る（見本用）"""
    if scale != 1.0:
        base = base.scaled(max(1, int(base.width() * scale)), max(1, int(base.height() * scale)),
                           Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        rects = {k: tuple(v * scale for v in r) for k, r in rects.items()}
    base = base.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    a = _arr(base)
    skin = {k: _border_color(a, rects[k]) for k in rects}
    lash = {k: _dark_color(a, rects[k]) for k in ("le", "re") if k in rects}
    out = {}
    for m in range(3):
        for e in range(3):
            img = base.copy()
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            # 目
            for k in ("le", "re"):
                if k not in rects or e == 0:
                    continue
                x, y, w, h = rects[k]
                if e == 2:     # 閉じた目：肌でぬって、下向きの弧
                    _fill_skin(p, (x, y, w, h), skin[k])
                    pen = QPen(lash[k], max(2.0, h * 0.09))
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    p.setPen(pen)
                    path = QPainterPath(QPointF(x + w * 0.06, y + h * 0.55))
                    path.quadTo(QPointF(x + w * 0.5, y + h * 0.82), QPointF(x + w * 0.94, y + h * 0.55))
                    p.drawPath(path)
                else:          # 半目：上半分にまぶたを下ろす
                    _fill_skin(p, (x, y, w, h), skin[k], top_frac=0.5)
                    pen = QPen(lash[k], max(2.0, h * 0.1))
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    p.setPen(pen)
                    path = QPainterPath(QPointF(x + w * 0.04, y + h * 0.5))
                    path.quadTo(QPointF(x + w * 0.5, y + h * 0.42), QPointF(x + w * 0.96, y + h * 0.5))
                    p.drawPath(path)
            # 口
            if "m" in rects and m > 0:
                x, y, w, h = rects["m"]
                cx, cy = x + w / 2, y + h / 2
                _fill_skin(p, (x + w * 0.1, y + h * 0.15, w * 0.8, h * 0.7), skin["m"])
                mw, mh = (w * 0.55, h * 0.45) if m == 1 else (w * 0.72, h * 0.85)
                mouth = QPainterPath()
                mouth.addEllipse(QPointF(cx, cy), mw / 2, mh / 2)
                p.fillPath(mouth, QColor(mouth_color))
                p.save()
                p.setClipPath(mouth)
                tongue = QPainterPath()
                tongue.addEllipse(QPointF(cx, cy + mh * 0.42), mw * 0.36, mh * 0.32)
                p.fillPath(tongue, QColor("#e2788a"))
                p.restore()
                pen = QPen(QColor(mouth_color).darker(150), max(1.5, h * 0.06))
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(mouth)
            p.end()
            out[(m, e)] = img
    return out


def frame_path(rig_dir, m, e):
    return os.path.join(rig_dir, f"m{m}_e{e}.png")


def rig_ok(rig_dir):
    return bool(rig_dir) and os.path.exists(frame_path(rig_dir, 0, 0))


# ---------------------------------------------------------------------
# いつ口を開けて、いつまばたきするか
# ---------------------------------------------------------------------
def mouth_levels(env, sens):
    """声の大きさから口の開き 0〜2（1/30 秒ごと）。ずっと全開にならないよう、ときどき閉じる"""
    if not env:
        return []
    peak = max(env) or 1.0
    k = 0.55 - 0.05 * max(1, min(10, sens))
    lo, hi = max(0.004, peak * k), max(0.008, peak * min(0.9, k * 2.0))
    out, run = [], 0
    for v in env:
        if v > lo:
            run += 1
            lv = 2 if v > hi else 1
            if (run - 1) % 6 >= 4:      # 4 コマ開いて 2 コマ少し閉じる
                lv = max(0, lv - 1)
            out.append(lv)
        else:
            run = 0
            out.append(0)
    return out


BLINK = [1, 2, 2, 1]       # 半目 → 閉じる → 閉じる → 半目（1/30 秒ずつ）


def blink_level(t, every, key=""):
    """t 秒のときの目（0=開く 1=半目 2=閉じる）。間隔は少しずつばらつかせる"""
    if every <= 0:
        return 0
    n = int(t // every)
    h = int(hashlib.md5(f"{key}{n}".encode()).hexdigest()[:6], 16) / 0xFFFFFF
    start = n * every + h * every * 0.7
    i = int((t - start) * 30)
    return BLINK[i] if 0 <= i < len(BLINK) else 0


# ---------------------------------------------------------------------
# 目と口を囲む画面
# ---------------------------------------------------------------------
class RigCanvas(QWidget):
    changed = Signal()

    def __init__(self, img: QImage, rects):
        super().__init__()
        self.img = img
        self.rects = dict(rects)
        self.part = 0
        self.drag = None
        self.setMinimumSize(420, 520)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _geo(self):
        s = min(self.width() / self.img.width(), self.height() / self.img.height())
        ox = (self.width() - self.img.width() * s) / 2
        oy = (self.height() - self.img.height() * s) / 2
        return s, ox, oy

    def to_img(self, pt):
        s, ox, oy = self._geo()
        return (pt.x() - ox) / s, (pt.y() - oy) / s

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#cfd8dc"))
        s, ox, oy = self._geo()
        p.drawImage(QRectF(ox, oy, self.img.width() * s, self.img.height() * s), self.img)
        for i, (k, label, col) in enumerate(PARTS):
            if k in self.rects:
                x, y, w, h = self.rects[k]
                r = QRectF(ox + x * s, oy + y * s, w * s, h * s)
                p.setPen(QPen(QColor(col), 3 if i == self.part else 2,
                              Qt.PenStyle.SolidLine if i == self.part else Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(r)
                p.setPen(QColor(col))
                p.drawText(r.topLeft() + QPointF(0, -4), label.split(" ")[0])
        if self.drag:
            p.setPen(QPen(QColor(PARTS[self.part][2]), 2))
            p.drawRect(QRectF(self.drag[0], self.drag[1]).normalized())
        p.end()

    def mousePressEvent(self, e):
        self.drag = [e.position(), e.position()]

    def mouseMoveEvent(self, e):
        if self.drag:
            self.drag[1] = e.position()
            self.update()

    def mouseReleaseEvent(self, e):
        if not self.drag:
            return
        a, b = self.to_img(self.drag[0]), self.to_img(self.drag[1])
        self.drag = None
        x, y = min(a[0], b[0]), min(a[1], b[1])
        w, h = abs(a[0] - b[0]), abs(a[1] - b[1])
        if w > 4 and h > 3:
            self.rects[PARTS[self.part][0]] = [round(x), round(y), round(w), round(h)]
            if self.part < len(PARTS) - 1:
                self.part += 1
            self.changed.emit()
        self.update()


class RigDialog(QDialog):
    def __init__(self, parent, cast):
        super().__init__(parent)
        self.cast = cast
        self.setWindowTitle("🪄 1枚の絵から口パク・まばたきを作る")
        self.resize(1000, 720)
        img = QImage(cast.path)
        self.canvas = RigCanvas(img, cast.rig or {})
        self.canvas.changed.connect(self.on_changed)
        self.step = QLabel()
        self.step.setWordWrap(True)
        f = self.step.font()
        f.setPointSizeF(f.pointSizeF() + 2)
        f.setBold(True)
        self.step.setFont(f)
        left = QVBoxLayout()
        left.addWidget(self.step)
        left.addWidget(self.canvas, 1)
        br = QHBoxLayout()
        for i, (k, label, _) in enumerate(PARTS):
            b = QPushButton(label + " を囲み直す")
            b.clicked.connect(lambda _=False, i=i: self.set_part(i))
            br.addWidget(b)
        left.addLayout(br)

        right = QVBoxLayout()
        right.addWidget(QLabel("できあがりの見本"))
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(300, 400)
        self.preview.setStyleSheet("background:#5a7a5a;")
        right.addWidget(self.preview, 1)
        form = QFormLayout()
        self.mcolor = QSlider(Qt.Orientation.Horizontal)
        self.mcolor.setRange(0, 3)
        self.blink = QCheckBox("ときどきまばたきする")
        self.blink.setChecked(cast.blink)
        self.every = QDoubleSpinBox()
        self.every.setRange(1.5, 15.0)
        self.every.setSingleStep(0.5)
        self.every.setSuffix(" 秒くらいごと")
        self.every.setValue(cast.blink_every)
        form.addRow("口の中の色", self.mcolor)
        form.addRow("", self.blink)
        form.addRow("まばたき", self.every)
        right.addLayout(form)
        note = QLabel("目や口のまわりに髪がかかっているときは、髪に重ならないように小さめに囲むと自然になります。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#888;")
        right.addWidget(note)
        bb = QDialogButtonBox()
        self.ok = bb.addButton("✔ この口パク・まばたきを使う", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton("やめる", QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self.accept_rig)
        bb.rejected.connect(self.reject)
        right.addWidget(bb)
        lay = QHBoxLayout(self)
        lay.addLayout(left, 3)
        lay.addLayout(right, 2)

        self.frames = {}
        self.base = img
        # 見本は小さい絵で作る（大きな絵のままだと、囲むたびに数秒止まる）
        self.pscale = min(1.0, 900 / max(1, img.height()), 600 / max(1, img.width()))
        self.later = QTimer(self)
        self.later.setSingleShot(True)
        self.later.setInterval(120)
        self.later.timeout.connect(self.rebuild)
        self.anim = QTimer(self)
        self.anim.setInterval(33)
        self.anim.timeout.connect(self.tick)
        self.t = 0.0
        self.mcolor.valueChanged.connect(lambda *_: self.later.start())
        self.set_part(len([k for k, *_ in PARTS if k in self.canvas.rects]) % len(PARTS))
        self.rebuild()

    MOUTH_COLORS = ["#7a1f2e", "#5a1420", "#a3303f", "#3a1a1a"]

    def set_part(self, i):
        self.canvas.part = i
        k, label, _ = PARTS[i]
        self.step.setText(f"{label}を、マウスでドラッグして四角く囲んでください")
        self.canvas.update()

    def on_changed(self):
        done = all(k in self.canvas.rects for k, *_ in PARTS)
        if done:
            self.step.setText("✅ 3 つとも囲めました。右の見本を見て、ずれていたら囲み直してください")
        else:
            self.set_part(self.canvas.part)
        self.later.start()

    def rebuild(self):
        if not all(k in self.canvas.rects for k, *_ in PARTS):
            self.preview.setText("目と口を囲むと、\nここで動きます")
            self.ok.setEnabled(False)
            self.anim.stop()
            return
        try:
            if self.base.isNull():
                raise ValueError("絵を読み込めませんでした")
            imgs = render_frames(self.base, self.canvas.rects, self.MOUTH_COLORS[self.mcolor.value()], self.pscale)
        except Exception as e:
            self.preview.setText(f"作れませんでした：{e}")
            return
        self._pms = {k: QPixmap.fromImage(v).scaled(300, 400, Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation)
                     for k, v in imgs.items()}
        self.ok.setEnabled(True)
        self.anim.start()

    def tick(self):
        self.t += 0.033
        # 見本：しゃべるふり（口 0→1→2→1→0…）＋ まばたき
        phase = int(self.t * 30) % 60
        m = [0, 1, 2, 2, 1, 0][(phase // 3) % 6] if phase < 42 else 0
        e = blink_level(self.t, self.every.value() if self.blink.isChecked() else 0, "preview")
        self.preview.setPixmap(self._pms[(m, e)])

    def accept_rig(self):
        self.anim.stop()
        self.result_rects = dict(self.canvas.rects)
        self.result_color = self.MOUTH_COLORS[self.mcolor.value()]
        self.accept()

    def done(self, r):
        self.anim.stop()
        self.later.stop()
        super().done(r)


class _ImageOnly:
    """RigDialog に渡すための、絵だけの入れもの（キャラがまだないとき用）"""

    def __init__(self, path, rig=None, blink=True, blink_every=4.0):
        self.path = path
        self.rig = dict(rig or {})
        self.blink = blink
        self.blink_every = blink_every
        self.uid = hashlib.sha1(path.encode("utf-8")).hexdigest()[:10]


def build_rig(parent, path, rig=None, blink=True, blink_every=4.0):
    """絵の目と口を囲んでもらい、口パク・まばたきの絵を作る。
    できたら {"rig": 囲み, "rig_dir": 絵の場所, "blink": ..., "blink_every": ...}、やめたら None"""
    import uuid
    from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog
    if rig and rig.get("psd") and os.path.exists(rig["psd"]):
        # PSD から作った立ち絵：PSD の画面で選び直す（戻り値に新しい "path" も入る）
        from .psdtachie import psd_tachie
        return psd_tachie(parent, rig["psd"], rig, blink, blink_every)
    d = RigDialog(parent, _ImageOnly(path, rig, blink, blink_every))
    if d.exec() != QDialog.DialogCode.Accepted:
        return None
    out = os.path.join(RIG_ROOT, uuid.uuid4().hex[:12])
    prog = QProgressDialog("口パク・まばたきの絵を作っています…", None, 0, 9, parent)
    prog.setWindowTitle("口パク・まばたき")
    prog.setWindowModality(Qt.WindowModality.WindowModal)
    prog.setMinimumDuration(0)
    prog.setValue(0)
    QApplication.processEvents()

    def step(n):
        prog.setValue(n)
        QApplication.processEvents()      # 画面が「応答なし」にならないように

    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        make_frames(path, d.result_rects, out, d.result_color, progress=step)
    except Exception as ex:  # noqa: BLE001
        QMessageBox.warning(parent, "口パク・まばたき", f"作れませんでした：\n{ex}")
        return None
    finally:
        QApplication.restoreOverrideCursor()
        prog.close()
    return {"rig": d.result_rects, "rig_dir": out, "blink": d.blink.isChecked(), "blink_every": d.every.value()}
