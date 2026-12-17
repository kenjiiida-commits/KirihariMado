"""きりはり窓 — YouTube 向けのかんたん動画編集ソフト"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

from PySide6.QtCore import Qt, QSettings, QProcess, QTimer, QSize, QUrl
from PySide6.QtGui import QAction, QColor, QKeySequence, QShortcut, QIcon, QFont, QImage, QPixmap, QPainter, QCursor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QDialog, QDialogButtonBox, QInputDialog, QMenu, QColorDialog, QComboBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton, QScrollArea,
    QSizePolicy, QSlider, QSpinBox, QSplitter, QStackedWidget, QToolBar, QToolButton, QVBoxLayout,
    QWidget,
)

from .busy import run as busy_run
from . import APP_NAME, __version__
from .media import (AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, VOICE_EXT, ext, fmt_time, parse_srt,
                    probe, tools_ok, voicevox_text)
from .bgremove import has_transparent_edge, output_path, remove_bg
from .analysis import MODES, MediaCache, detect_args, keep_segments, parse_detect
from .model import (CAST_COLORS, CAST_POSITIONS, RESOLUTIONS, Cast, Chapter, Clip, Overlay, Project, Telop,
                    Voice, new_uid)
from .preview import Engine, PreviewView
from .render import build_command
from .timeline import Timeline

PROJECT_FILTER = "きりはり窓プロジェクト (*.kirihari)"
VIDEO_FILTER = "動画・画像 (" + " ".join("*" + e for e in sorted(VIDEO_EXT | IMAGE_EXT)) + ")"
VOICE_FILTER = "声 (*.wav)"
IMAGE_FILTER = "画像 (" + " ".join("*" + e for e in sorted(IMAGE_EXT)) + ")"
# 立ち絵は PSD（レイヤーに分かれた絵）も選べる
CHARA_FILTER = "画像・PSD (" + " ".join("*" + e for e in sorted(IMAGE_EXT)) + " *.psd *.PSD)"
AUTOSAVE_DIR = os.path.expanduser("~/.local/share/kirihari-mado")
AUTOSAVE = os.path.join(AUTOSAVE_DIR, "autosave.kirihari")
AUTOSAVE_META = os.path.join(AUTOSAVE_DIR, "autosave.json")
AUDIO_FILTER = "音楽 (" + " ".join("*" + e for e in sorted(AUDIO_EXT)) + ")"


def time_spin(maximum=36000.0):
    s = QDoubleSpinBox()
    s.setDecimals(2)
    s.setRange(0.0, maximum)
    s.setSingleStep(0.1)
    s.setSuffix(" 秒")
    s.setKeyboardTracking(False)
    return s


def big_button(text, slot, tip=""):
    b = QPushButton(text)
    b.setMinimumHeight(44)
    b.setStyleSheet("QPushButton{text-align:left; padding:6px 12px; font-size:11pt;}")
    b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    b.clicked.connect(lambda *_: slot())     # 「押された」という印は渡さない
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if tip:
        b.setToolTip(tip)
    return b


def small_button(text, slot, tip=""):
    b = QPushButton(text)
    b.clicked.connect(lambda *_: slot())     # 「押された」という印は渡さない
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if tip:
        b.setToolTip(tip)
    return b


def title_label(text):
    l = QLabel(text)
    f = l.font()
    f.setPointSizeF(f.pointSizeF() + 3)
    f.setBold(True)
    l.setFont(f)
    return l


def note_label(text):
    l = QLabel(text)
    l.setWordWrap(True)
    l.setStyleSheet("color:#888;")
    return l


class SilenceDialog(QDialog):
    def __init__(self, parent, has_audio):
        super().__init__(parent)
        self.setWindowTitle("無音・止まった所の自動カット")
        l = QVBoxLayout(self)
        l.addWidget(note_label("選んだ動画の中から、いらない所を探してまとめて切ります。\n"
                               "あとから Ctrl+Z で元に戻せます。"))
        f = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItems(["音がない所（しゃべっていない所）", "画面が止まっている所（画面録画向け）",
                            "音がなく、画面も止まっている所"])
        if not has_audio:
            self.mode.setCurrentIndex(1)
            for i in (0, 2):
                self.mode.model().item(i).setEnabled(False)
        self.noise = QSlider(Qt.Orientation.Horizontal)
        self.noise.setRange(-55, -20)
        self.noise.setValue(-35)
        self.noise_label = QLabel()
        nr = QHBoxLayout()
        nr.addWidget(QLabel("とても静か"))
        nr.addWidget(self.noise, 1)
        nr.addWidget(QLabel("少しうるさくても"))
        self.min_dur = time_spin(10)
        self.min_dur.setMinimum(0.2)
        self.min_dur.setValue(0.8)
        self.pad = time_spin(2)
        self.pad.setValue(0.15)
        f.addRow("探す所", self.mode)
        f.addRow("無音とみなす静かさ", nr)
        f.addRow("何秒以上続いたら切る", self.min_dur)
        f.addRow("前後に残す余白", self.pad)
        l.addLayout(f)
        self.noise_row = nr
        self.mode.currentIndexChanged.connect(self._mode)
        self._mode()
        bb = QDialogButtonBox()
        ok = bb.addButton("✂ 探して切る", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setDefault(True)
        bb.addButton("やめる", QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        l.addWidget(bb)
        self.resize(520, 0)

    def _mode(self):
        self.noise.setEnabled(self.mode.currentIndex() != 1)

    def values(self):
        return MODES[self.mode.currentIndex()], self.noise.value(), self.min_dur.value(), self.pad.value()


class BgRemoveDialog(QDialog):
    """背景を透明にする：前と後を見比べながら調整"""

    def __init__(self, parent, path):
        super().__init__(parent)
        self.setWindowTitle("背景を透明にする")
        self.src = QImage(path)
        self.result = None
        l = QVBoxLayout(self)
        l.addWidget(note_label("右側の「透明にした後」を見ながら、スライダーで消す強さを調整してください。\n"
                               "市松模様やみどり色の所が、透明になる所です。"))
        row = QHBoxLayout()
        self.before = QLabel()
        self.after = QLabel()
        for lab, title in ((self.before, "元の絵"), (self.after, "透明にした後")):
            box = QVBoxLayout()
            box.addWidget(QLabel(title), alignment=Qt.AlignmentFlag.AlignHCenter)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lab.setMinimumSize(300, 420)
            box.addWidget(lab, 1)
            row.addLayout(box)
        l.addLayout(row, 1)
        f = QFormLayout()
        self.tol = QSlider(Qt.Orientation.Horizontal)
        self.tol.setRange(5, 150)
        self.tol.setValue(40)
        tr = QHBoxLayout()
        tr.addWidget(QLabel("弱い"))
        tr.addWidget(self.tol, 1)
        tr.addWidget(QLabel("強い"))
        self.holes = QCheckBox("腕と体のすき間など、囲まれた所の背景も消す（目の白い所が消えることもあります）")
        self.holes.setStyleSheet("")
        f.addRow("消す強さ", tr)
        f.addRow("", self.holes)
        self.green = QCheckBox("みどり色の上で確かめる")
        f.addRow("", self.green)
        l.addLayout(f)
        bb = QDialogButtonBox()
        ok = bb.addButton("✔ この絵を使う", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setDefault(True)
        bb.addButton("やめる", QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        l.addWidget(bb)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.update_preview)
        self.tol.valueChanged.connect(self.timer.start)
        self.holes.toggled.connect(self.timer.start)
        self.green.toggled.connect(self.update_preview)
        self.resize(760, 640)
        self.before.setPixmap(QPixmap.fromImage(self.src).scaled(
            300, 420, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self.update_preview()

    def settings(self):
        return self.tol.value(), self.holes.isChecked()

    def update_preview(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.result = remove_bg(self.src, *self.settings())
        finally:
            QApplication.restoreOverrideCursor()
        sm = self.result.scaled(300, 420, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        canvas = QImage(sm.size(), QImage.Format.Format_RGB32)
        p = QPainter(canvas)
        if self.green.isChecked():
            canvas.fill(QColor("#3fae5a"))
        else:
            for y in range(0, sm.height(), 12):
                for x in range(0, sm.width(), 12):
                    p.fillRect(x, y, 12, 12, QColor("#cfcfcf") if (x // 12 + y // 12) % 2 else QColor("#ffffff"))
        p.drawImage(0, 0, sm)
        p.end()
        self.after.setPixmap(QPixmap.fromImage(canvas))



class WrapBar(QWidget):
    """上のボタンの列。窓がせまいときは、右半分（作る→書き出す→投稿）を 2 段目に下ろす。
    （ツールバーの「»」で出る 2 段目は、マウスが外に出ると閉じてしまうので使わない）"""

    def __init__(self):
        super().__init__()
        self.groups = [QWidget(), QWidget()]
        self.lays = []
        for g in self.groups:
            h = QHBoxLayout(g)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(2)
            self.lays.append(h)
        self.cur = self.lays[0]
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(2, 2, 2, 2)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(4)
        self.two = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._place(False)

    def begin_right(self):
        self.cur = self.lays[1]

    def addWidget(self, w):
        self.cur.addWidget(w)
        return w

    def addAction(self, a):
        b = QToolButton()
        b.setDefaultAction(a)
        b.setAutoRaise(True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cur.addWidget(b)
        return b

    def addSeparator(self):
        f = QFrame()
        f.setFrameShape(QFrame.Shape.VLine)
        f.setStyleSheet("color:#c8c8c8;")
        self.cur.addWidget(f)

    def _place(self, two):
        if two == self.two:
            return
        self.two = two
        for g in self.groups:
            self.grid.removeWidget(g)
        for c in range(3):
            self.grid.setColumnStretch(c, 0)
        if two:
            self.grid.addWidget(self.groups[0], 0, 0, Qt.AlignmentFlag.AlignLeft)
            self.grid.addWidget(self.groups[1], 1, 0, Qt.AlignmentFlag.AlignRight)
            self.grid.setColumnStretch(0, 1)
        else:
            self.grid.addWidget(self.groups[0], 0, 0, Qt.AlignmentFlag.AlignLeft)
            self.grid.addWidget(self.groups[1], 0, 2, Qt.AlignmentFlag.AlignRight)
            self.grid.setColumnStretch(1, 1)
        self.updateGeometry()

    def _need(self):
        return self.groups[0].sizeHint().width() + self.groups[1].sizeHint().width() + 24

    def minimumSizeHint(self):
        sz = super().minimumSizeHint()
        sz.setWidth(max(g.sizeHint().width() for g in self.groups) + 8)
        return sz

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place(e.size().width() < self._need())

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("kirihari-mado", "kirihari-mado")
        self.proj = Project()
        self.path = ""
        self.dirty = False
        self._loading = False
        self.sel = ("", -1)
        self.undo_stack: list[str] = []
        self.redo_stack: list[str] = []
        self._undo_key = None
        self._undo_time = 0.0
        self.workdir = tempfile.mkdtemp(prefix="kirihari-")
        self.proc = None
        self.resize(1360, 880)
        self.setAcceptDrops(True)

        # ---- プレビュー ----
        self.view = PreviewView()
        self.view.files_dropped.connect(lambda f: self.add_files(f, "", None))
        self.view.item_pressed.connect(self.on_preview_pressed)
        self.view.item_moved.connect(self.on_preview_moved)
        self.cache = MediaCache(self.workdir, self)
        self.engine = Engine(self.view, self, cache=self.cache)
        from .proxy import ProxyMaker
        self.proxy = ProxyMaker(self)
        self.engine.proxy = self.proxy
        self.proxy.started.connect(lambda src: self.flash_hint(
            f"「{os.path.basename(src)}」は重い動画なので、プレビュー用の軽いコピーを作っています"
            "（書き出しは元の画質のままです）"))
        self.proxy.ready.connect(self._proxy_ready)
        self.engine.tick.connect(self.on_tick)
        self.engine.playing_changed.connect(self.on_playing)

        self.play_btn = QPushButton("▶")
        self.play_btn.setFixedSize(QSize(64, 40))
        f = self.play_btn.font()
        f.setPointSizeF(f.pointSizeF() + 6)
        self.play_btn.setFont(f)
        self.play_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.play_btn.setToolTip("再生／一時停止（スペースキー）")
        self.play_btn.clicked.connect(self.engine.toggle)
        home_btn = small_button("⏮", lambda: self.engine.seek(0), "最初へ（Home）")
        home_btn.setFixedSize(QSize(44, 40))
        self.time_label = QLabel()
        tf = QFont("monospace")
        tf.setPointSizeF(self.font().pointSizeF() + 2)
        self.time_label.setFont(tf)
        trans = QHBoxLayout()
        trans.addStretch()
        trans.addWidget(home_btn)
        trans.addWidget(self.play_btn)
        trans.addSpacing(10)
        trans.addWidget(self.time_label)
        trans.addStretch()
        pv = QWidget()
        pvl = QVBoxLayout(pv)
        pvl.setContentsMargins(0, 0, 0, 0)
        pvl.addWidget(self.view, 1)
        pvl.addLayout(trans)

        # ---- 右側：選んだものの設定 ----
        self.panel = QStackedWidget()
        self.page_start = self._page_start()
        self.page_clip = self._page_clip()
        self.page_voice = self._page_voice()
        self.page_telop = self._page_telop()
        self.page_bgm = self._page_bgm()
        self.page_chara = self._page_cast()
        self.page_overlay = self._page_overlay()
        for pg in (self.page_start, self.page_clip, self.page_voice, self.page_telop, self.page_bgm,
                   self.page_chara, self.page_overlay):
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            sc.setFrameShape(QFrame.Shape.NoFrame)
            sc.setWidget(pg)
            self.panel.addWidget(sc)
        self.panel.setMinimumWidth(330)

        top = QSplitter(Qt.Orientation.Horizontal)
        top.addWidget(pv)
        top.addWidget(self.panel)
        top.setStretchFactor(0, 1)
        top.setSizes([1000, 360])

        # ---- タイムライン ----
        self.timeline = Timeline()
        self.timeline.seek.connect(self.engine.seek)
        self.timeline.selected.connect(self.on_timeline_select)
        self.timeline.about_to_change.connect(lambda: self.push_undo())
        self.timeline.changed.connect(self.after_change)
        self.timeline.hint.connect(lambda s: self.hint_label.setText(s or self.default_hint))
        self.timeline.files_dropped.connect(lambda row, files, t: self.add_files(files, row, t))
        self.timeline.context.connect(self.on_context)
        self.timeline.cache = self.cache
        self.cache.updated.connect(self.timeline.update)
        self.cache.updated.connect(self.engine.refresh)
        self.tl_scroll = QScrollArea()
        self.tl_scroll.setWidget(self.timeline)
        self.tl_scroll.setWidgetResizable(True)
        self.tl_scroll.setMinimumHeight(self.timeline.minimumHeight() + 18)

        self.timeline.add_requested.connect(self.on_row_add)
        self.tl_scroll.horizontalScrollBar().valueChanged.connect(lambda *_: self.timeline.update())

        # 「＋」から出すメニュー（声・重ね）
        self.auto_telop = QCheckBox("テロップも自動で")
        self.auto_telop.setChecked(self.settings.value("voice/auto_telop", True, type=bool))
        self.auto_telop.toggled.connect(lambda on: self.settings.setValue("voice/auto_telop", bool(on)))
        self.voice_menu = QMenu(self)
        self.voice_menu.addAction("📜 台本から声を作る（VOICEVOX）", lambda *_: self.open_script())
        self.voice_menu.addAction("＋ 声のファイル（.wav）を入れる", lambda *_: self.add_voices())
        self.voice_menu.addAction("📄 字幕ファイル（.srt）を声にする", lambda *_: self.pick_srt())
        self.voice_menu.addSeparator()
        a_tel = self.voice_menu.addAction("💬 声を入れたらテロップも自動で作る")
        a_tel.setCheckable(True)
        a_tel.setChecked(self.auto_telop.isChecked())
        a_tel.toggled.connect(self.auto_telop.setChecked)
        self.voice_menu.addAction("📖 読み方の辞書", lambda *_: self.open_yomi())
        ov_menu = QMenu(self)
        ov_menu.addAction("🔊 効果音を入れる", lambda *_: self.add_sound())
        ov_menu.addAction("🖼 画像を重ねる", lambda *_: self.add_overlay_image())
        ov_menu.addAction("🔍 ズームを入れる", lambda *_: self.add_zoom())
        ov_menu.addSeparator()
        ov_menu.addAction("🎞 最後に入れる映像を付ける", lambda *_: self.add_outro())
        ov_menu.addAction("🎞 最後に入れる映像を登録する…", lambda *_: self.register_outro())
        ov_menu.addAction("🎬 終わりの画面（エンド画面）を付ける", lambda *_: self.add_end_screen())
        self.ov_menu = ov_menu

        # タイムラインの下：直す道具だけ
        tools = QHBoxLayout()
        lab = QLabel("直す：")
        lab.setStyleSheet("color:#9aa0a8; font-weight:bold;")
        tools.addWidget(lab)
        self.split_btn = small_button("✂ 分割 (S)", self.split_here, "赤い線の所で 2 つに切る")
        self.del_btn = small_button("🗑 削除 (Del)", self.delete_selected, "選んでいるものを消す")
        tools.addWidget(self.split_btn)
        tools.addWidget(self.del_btn)
        tools.addWidget(small_button("🔇 無音カット", self.silence_cut,
                                     "選んだ動画の、音がない所・画面が止まっている所を自動で切る"))
        tools.addWidget(small_button("🔖 チャプター", self.add_chapter, "赤い線の所にチャプター（目次）を入れる"))
        tools.addSpacing(16)
        tip = QLabel("素材は、タイムラインの段の名前の横の「＋」から入れます")
        tip.setStyleSheet("color:#7d838b;")
        tools.addWidget(tip)
        tools.addStretch()
        self.total_label = QLabel()
        tools.addWidget(self.total_label)
        tools.addSpacing(16)
        tools.addWidget(QLabel("拡大"))
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(3, 400)
        self.zoom.setValue(50)
        self.zoom.setFixedWidth(160)
        self.zoom.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.zoom.valueChanged.connect(self.on_zoom)
        tools.addWidget(self.zoom)

        self.default_hint = "スペースで再生 ／ 素材はドラッグで並べ替え・端をつまんで長さ変更 ／ ✂ で分割 ／ Ctrl+Z で元に戻す"
        self.hint_label = QLabel(self.default_hint)
        self.hint_label.setStyleSheet("color:#9a9a9a; padding:2px 4px;")

        tl_box = QWidget()
        tll = QVBoxLayout(tl_box)
        tll.setContentsMargins(6, 2, 6, 2)
        tll.addLayout(tools)
        tll.addWidget(self.tl_scroll, 1)
        tll.addWidget(self.hint_label)

        main = QSplitter(Qt.Orientation.Vertical)
        main.addWidget(top)
        main.addWidget(tl_box)
        main.setStretchFactor(0, 1)
        main.setSizes([560, 320])
        self.setCentralWidget(main)

        self._build_toolbar()
        self._shortcuts()
        self.set_project(Project())
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setInterval(60_000)
        self.autosave_timer.timeout.connect(self.autosave)
        self.autosave_timer.start()
        QTimer.singleShot(500, self.check_recover)
        if not self.settings.value("help/shown", False, type=bool):   # はじめて起動したときだけ
            self.settings.setValue("help/shown", True)
            QTimer.singleShot(900, lambda: self.open_help("welcome"))
        if not tools_ok():
            QTimer.singleShot(300, lambda: QMessageBox.warning(
                self, APP_NAME, "ffmpeg が見つかりません。\n端末で次を実行してください：\n\nsudo apt install ffmpeg"))

    # ================================================================
    # 画面づくり
    # ================================================================
    def _build_toolbar(self):
        holder = QToolBar("メイン")
        holder.setMovable(False)
        self.addToolBar(holder)
        tb = WrapBar()
        holder.addWidget(tb)
        self.topbar = tb

        def act(text, slot, tip=""):
            a = QAction(text, self)
            a.triggered.connect(lambda *_: slot())
            a.setToolTip(tip or text)
            tb.addAction(a)
            return a

        def step(text):
            lab = QLabel(text)
            lab.setStyleSheet("color:#8a9099; font-weight:bold; padding:0 4px 0 10px;")
            tb.addWidget(lab)

        def arrow():
            lab = QLabel("→")
            lab.setStyleSheet("color:#6b7178; font-size:18px; padding:0 6px;")
            tb.addWidget(lab)

        def btn(text, slot, tip, style="QPushButton{padding:6px 12px;}"):
            b = QPushButton(text)
            b.setStyleSheet(style)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda *_: slot())
            tb.addWidget(b)
            return b

        # ファイル（新規・開く・保存・いつもの設定）
        fb = QToolButton()
        fb.setText("📁 ファイル")
        fb.setToolTip("新規・開く・保存・いつもの設定")
        fb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        fb.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        fm = QMenu(fb)
        fm.addAction("📄 新しく作る", lambda *_: self.new_project())
        fm.addAction("📂 開く…", lambda *_: self.open_project())
        fm.addAction("💾 保存（Ctrl+S）", lambda *_: self.save())
        fm.addSeparator()
        tm = fm.addMenu("⭐ いつもの設定")
        a = tm.addAction("💾 今の設定を「いつもの設定」として保存")
        a.triggered.connect(lambda *_: self.save_template())
        a = tm.addAction("⭐ 「いつもの設定」を今の動画に当てはめる")
        a.triggered.connect(lambda *_: self.apply_template())
        tm.addSeparator()
        self.act_tpl_auto = tm.addAction("新しく作るときや、編集指示・台本で使う")
        self.act_tpl_auto.setCheckable(True)
        self.act_tpl_auto.setChecked(self.settings.value("template/auto", True, type=bool))
        self.act_tpl_auto.toggled.connect(lambda on: self.settings.setValue("template/auto", bool(on)))
        a = tm.addAction("中身を見る")
        a.triggered.connect(lambda *_: self.show_template())
        fb.setMenu(fm)
        tb.addWidget(fb)
        tb.addSeparator()
        self.undo_act = act("↶ 戻す", self.undo, "元に戻す（Ctrl+Z）")
        self.redo_act = act("↷ やり直す", self.redo, "やり直す（Ctrl+Shift+Z）")
        tb.addSeparator()
        tb.addWidget(QLabel(" 動画の形 "))
        self.res_combo = QComboBox()
        self.res_combo.addItems(list(RESOLUTIONS.keys()))
        self.res_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.res_combo.currentTextChanged.connect(self.on_resolution)
        tb.addWidget(self.res_combo)
        tb.begin_right()     # ここから右（窓がせまいときは 2 段目にまわる）

        # ① 作る
        step("① 作る")
        btn("🪄 おまかせ", self.open_auto, "台本と素材から、声・映像・テロップ・ズーム・効果音まで自動で組み立てる",
            "QPushButton{background:#e8890c; color:white; font-weight:bold; padding:6px 14px;"
            " border-radius:4px;} QPushButton:hover{background:#f59a22;}")
        tb.addWidget(QLabel(" "))
        cl = QPushButton("🤝 Claudeと相談 ▾")
        cl.setStyleSheet("QPushButton{background:#c96442; color:white; font-weight:bold; padding:6px 14px;"
                         " border-radius:4px;} QPushButton::menu-indicator{width:0;}")
        cl.setToolTip("素材を Claude に送って相談し、返ってきた編集指示ファイルで組み立てる")
        cl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        cm = QMenu(self)
        cm.addAction("📦 ① 相談用の zip を作る（Claude に送る）", lambda *_: self.consult_zip())
        cm.addAction("📥 ② Claude の編集指示を読み込む", lambda *_: self.load_plan_file())
        cm.addSeparator()
        cm.addAction("🌌 そらみ窓の台本と録画から作る…", lambda *_: self.from_soramado_script())
        cm.addAction("📚 きき窓のフォルダから作る（条文・判例の読み上げ）…", lambda *_: self.from_kiki_folder())
        cm.addAction("📚 きき窓のフォルダをまとめて書き出す（章ごとに 1 本ずつ）…", lambda *_: self.kiki_batch())
        cm.addSeparator()
        a_fit = cm.addAction("🎚 声が映像に収まらないとき、自動でそろえる")
        a_fit.setCheckable(True)
        a_fit.setChecked(self.settings.value("plan/fit", True, type=bool))
        a_fit.toggled.connect(lambda on: self.settings.setValue("plan/fit", bool(on)))
        cm.addAction("📂 素材の zip を開く（展開して素材にする）", lambda *_: self.open_material_zip())
        cm.addAction("❓ 使い方", lambda *_: self.consult_help())
        cl.setMenu(cm)
        tb.addWidget(cl)
        arrow()

        # ② 書き出す
        step("② 書き出す")
        btn("💾 動画を書き出す", self.export, "動画ファイル（.mp4）にする",
            "QPushButton{background:#2b7de9; color:white; font-weight:bold; padding:6px 16px;"
            " border-radius:4px;} QPushButton:hover{background:#3d8df5;}")
        exm = QToolButton()
        exm.setText("⚙")
        exm.setToolTip("書き出しの設定")
        exm.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        exm.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(exm)
        self.act_gpu = m.addAction("🚀 グラフィック機能で速く書き出す（使えるときだけ）")
        self.act_gpu.setCheckable(True)
        self.act_gpu.setChecked(self.settings.value("export/gpu", True, type=bool))
        self.act_gpu.toggled.connect(lambda on: self._set_gpu(on))
        self.act_check = m.addAction("📋 書き出す前におさらいチェックをする")
        self.act_check.setCheckable(True)
        self.act_check.setChecked(self.settings.value("export/check", True, type=bool))
        self.act_check.toggled.connect(lambda on: self.settings.setValue("export/check", bool(on)))
        m.addSeparator()
        a = m.addAction("📋 今すぐおさらいチェック")
        a.triggered.connect(lambda *_: self.review_check(manual=True))
        m.addSeparator()
        a = m.addAction("📦 投稿パックを作る（書き出した動画をまとめる）")
        a.triggered.connect(lambda *_: self.make_post_pack())
        a = m.addAction("🚀 グラフィック機能が使えるか調べる")
        a.triggered.connect(lambda *_: self.test_gpu())
        exm.setMenu(m)
        tb.addWidget(exm)
        arrow()

        # ③ 投稿
        step("③ 投稿")
        btn("🖼 サムネイル", self.open_thumbnail, "YouTube 用のサムネイル画像（1280×720）を作る")
        tb.addWidget(QLabel(" "))
        btn("🎨 かざり窓へ", self.send_to_kazari, "今の場面の絵・立ち絵・文字を、かざり窓（サムネイル作りのソフト）で開く")
        tb.addWidget(QLabel(" "))
        btn("📝 投稿の準備", self.open_post, "タイトル・概要欄・チャプター・字幕ファイルを作る")
        tb.addWidget(QLabel(" "))
        btn("📱 ショート", self.open_shorts, "見出しを選んで、縦長のショート動画を書き出す")
        tb.addSeparator()
        act("❓", lambda: self.open_help(), "使い方（F1）")

    def _shortcuts(self):
        def sc(key, slot):
            s = QShortcut(QKeySequence(key), self)
            s.activated.connect(lambda: None if self._typing() else slot())

        sc(Qt.Key.Key_Space, self.engine.toggle)
        sc("S", self.split_here)
        sc(Qt.Key.Key_Delete, self.delete_selected)
        sc(Qt.Key.Key_Backspace, self.delete_selected)
        sc(Qt.Key.Key_Home, lambda: self.engine.seek(0))
        sc(Qt.Key.Key_End, lambda: self.engine.seek(self.proj.total_length()))
        sc(Qt.Key.Key_Left, lambda: self.engine.seek(self.engine.t - 1 / self.proj.fps))
        sc(Qt.Key.Key_Right, lambda: self.engine.seek(self.engine.t + 1 / self.proj.fps))
        sc("Shift+Left", lambda: self.engine.seek(self.engine.t - 1))
        sc("Shift+Right", lambda: self.engine.seek(self.engine.t + 1))
        QShortcut(QKeySequence.StandardKey.Undo, self, activated=self.undo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, activated=self.redo)
        QShortcut(QKeySequence("Ctrl+Y"), self, activated=self.redo)
        QShortcut(QKeySequence.StandardKey.Save, self, activated=self.save)
        QShortcut(QKeySequence.StandardKey.Open, self, activated=self.open_project)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=lambda: self.select("", -1))
        QShortcut(QKeySequence(Qt.Key.Key_F1), self, activated=self.open_help_here)

    def _typing(self):
        w = QApplication.focusWidget()
        return isinstance(w, (QLineEdit, QPlainTextEdit, QAbstractSpinBox))

    # ---- 右側のページ ----
    def _page_start(self):
        w = QWidget()
        l = QVBoxLayout(w)
        l.addWidget(title_label("はじめかた"))
        hb = small_button("❓ 使い方（ヘルプ）を見る　F1", lambda: self.open_help())
        hb.setStyleSheet("QPushButton{padding:6px 10px;}")
        l.addWidget(hb)
        l.addWidget(note_label("上から順番にやれば、ずんだもん動画ができます。"))
        l.addSpacing(6)
        ab = big_button("🪄 おまかせで作る（いちばんかんたん）", self.open_auto,
                        "台本と素材を渡すだけで、自動で組み立てます")
        ab.setStyleSheet("QPushButton{text-align:left; padding:6px 12px; font-size:11pt; background:#e8890c;"
                         " color:white; font-weight:bold;}")
        l.addWidget(ab)
        l.addWidget(note_label("台本と、背景の画像や画面録画を渡すと、声・テロップ・映像の並び・ズーム・効果音まで"
                               "自動で作ります。できたあとで、下の①〜⑦で手直しもできます。"))
        cb = big_button("🤝 Claude と相談して作る", self.consult_help)
        l.addWidget(cb)
        l.addWidget(note_label("素材を Claude に送って構成や台本を相談し、返ってきた「編集指示.json」を読み込むと、"
                               "その通りに組み立てます。"))
        l.addSpacing(8)
        l.addWidget(big_button("① 動画・画像を入れる", self.add_clips, "背景にする画像、画面録画、撮った動画など"))
        l.addWidget(note_label("背景・立ち絵・画面録画など。下の「🎬 映像」に並びます。"))
        l.addWidget(big_button("② 台本から声を作る（VOICEVOX）", self.open_script))
        l.addWidget(note_label("「ずんだもん：こんにちは」のように台本を書くと、声・テロップ・チャプターが自動でできます。"
                               "書き出した .wav を「🗣 声」の横の「＋」で入れることもできます。"))
        l.addWidget(big_button("③ キャラの立ち絵を選ぶ（口パク）", self.add_cast))
        l.addWidget(note_label("立ち絵はクレジット（作者・入手先）と一緒に登録しておけば、次から選ぶだけ。"
                               "概要欄にもクレジットが自動で入ります。"))
        l.addWidget(big_button("④ BGM を入れる", self.choose_bgm))
        l.addWidget(note_label("動画の長さに合わせて自動でくり返します。"))
        l.addWidget(big_button("⑤ 動画を書き出す", self.export))
        l.addWidget(big_button("⑥ サムネイルを作る", self.open_thumbnail))
        l.addWidget(note_label("今の場面を背景に、大きな文字と立ち絵で YouTube 用のサムネイルを作ります。"))
        l.addWidget(big_button("⑦ 投稿の準備", self.open_post))
        l.addWidget(note_label("チャプター・概要欄（クレジット表記つき）・字幕ファイルを作ります。"))
        l.addSpacing(12)
        g = QGroupBox("操作のコツ")
        gl = QVBoxLayout(g)
        tips = QLabel(
            "・スペースキーで 再生／一時停止\n"
            "・いらない所を切る：赤い線を合わせて ✂分割 → 選んで 🗑削除\n"
            "・素材の両端をつまむ：長さを切り詰め\n"
            "・素材をドラッグ：順番の入れ替え\n"
            "・声・テロップをドラッグ：時間を動かす\n"
            "・ダブルクリック：テロップの文字を直す\n"
            "・右クリック：メニュー\n"
            "・Ctrl+マウスホイール：タイムラインの拡大\n"
            "・Ctrl+Z：元に戻す\n"
            "・🔇無音カット：しゃべっていない所・画面が止まった所をまとめて切る\n"
            "・✨重ね：効果音・画像・ズームを赤い線の所に入れる\n"
            "・1 分ごとに自動保存。落ちても次に起動したとき復元できます")
        tips.setWordWrap(True)
        gl.addWidget(tips)
        l.addWidget(g)
        l.addStretch()
        return w

    def _page_clip(self):
        w = QWidget()
        l = QVBoxLayout(w)
        self.clip_title = title_label("映像")
        l.addWidget(self.clip_title)
        self.clip_name = note_label("")
        l.addWidget(self.clip_name)
        f = QFormLayout()
        self.clip_in = time_spin()
        self.clip_out = time_spin()
        self.clip_img_len = time_spin(3600)
        self.clip_img_len.setMinimum(0.1)
        self.clip_len = QLabel()
        self.clip_len.setWordWrap(True)
        self.clip_vol = QSlider(Qt.Orientation.Horizontal)
        self.clip_vol.setRange(0, 100)
        self.clip_vol_label = QLabel()
        self.clip_vol_row = QWidget()
        vr = QHBoxLayout(self.clip_vol_row)
        vr.setContentsMargins(0, 0, 0, 0)
        vr.addWidget(self.clip_vol, 1)
        vr.addWidget(self.clip_vol_label)
        f.addRow("使い始め", self.clip_in)
        f.addRow("使い終わり", self.clip_out)
        f.addRow("表示する長さ", self.clip_img_len)
        f.addRow("使う長さ", self.clip_len)
        f.addRow("元の音の大きさ", self.clip_vol_row)
        self.clip_speed = QDoubleSpinBox()
        self.clip_speed.setRange(0.25, 2.0)
        self.clip_speed.setSingleStep(0.05)
        self.clip_speed.setDecimals(2)
        self.clip_speed.setSuffix(" 倍")
        self.clip_speed.setToolTip("1 より小さいとゆっくり、大きいと速くなります（音も同じ速さ）")
        self.clip_speed.valueChanged.connect(self.on_clip_edit)
        f.addRow("再生の速さ", self.clip_speed)
        self.clip_duck = QCheckBox("声が出ている間は、映像の音を小さくする（全部の映像）")
        self.clip_duck.setToolTip("ゲーム実況などで、映像の音を残したまま声を聞きやすくする")
        self.clip_duck.toggled.connect(self.on_clip_duck)
        f.addRow("", self.clip_duck)
        self.clip_form = f
        l.addLayout(f)
        l.addWidget(note_label("タイムラインで素材の両端をつまんでも長さを変えられます。"))
        l.addWidget(big_button("✂ 赤い線の所で分割", self.split_here))
        self.clip_silence_btn = big_button("🔇 無音・止まった所を自動カット", self.silence_cut)
        l.addWidget(self.clip_silence_btn)
        self.clip_zoom_btn = big_button("🔍 動いた所を自動でズーム", self.auto_zoom_clip)
        l.addWidget(self.clip_zoom_btn)
        l.addWidget(big_button("⧉ 複製する", self.dup_clip))
        l.addWidget(big_button("🗑 この素材を消す", self.delete_selected))
        l.addStretch()
        self.clip_in.valueChanged.connect(self.on_clip_edit)
        self.clip_out.valueChanged.connect(self.on_clip_edit)
        self.clip_img_len.valueChanged.connect(self.on_clip_edit)
        self.clip_vol.valueChanged.connect(self.on_clip_edit)
        return w

    def on_clip_duck(self, on):
        if self.proj.duck_clips != bool(on):
            self.push_undo()
            self.proj.duck_clips = bool(on)
            self.after_change()

    def _page_voice(self):
        w = QWidget()
        l = QVBoxLayout(w)
        l.addWidget(title_label("声"))
        self.voice_name = note_label("")
        l.addWidget(self.voice_name)
        f = QFormLayout()
        self.voice_text = QLineEdit()
        self.voice_start = time_spin()
        self.voice_len = QLabel()
        self.voice_vol = QSlider(Qt.Orientation.Horizontal)
        self.voice_vol.setRange(0, 100)
        self.voice_vol_label = QLabel()
        self.voice_cast = QComboBox()
        self.voice_cast.setToolTip("この声を話すキャラ（立ち絵の口パクとテロップの色が変わります）")
        self.voice_face = QComboBox()
        self.voice_face.setToolTip("このセリフからの立ち絵（表情）。次にこのキャラが話すまで続きます。\n"
                                   "台本で「ずんだもん（おどろき）：」のように書いても選べます")
        f.addRow("セリフ", self.voice_text)
        f.addRow("話す人", self.voice_cast)
        f.addRow("表情", self.voice_face)
        f.addRow("始まる時間", self.voice_start)
        f.addRow("長さ", self.voice_len)
        vr = QHBoxLayout()
        vr.addWidget(self.voice_vol, 1)
        vr.addWidget(self.voice_vol_label)
        f.addRow("音量", vr)
        l.addLayout(f)
        l.addWidget(big_button("▶ ここから再生", self.play_from_selected))
        self.voice_mk_telop = big_button("💬 この声のテロップを作る", self.make_voice_telop)
        l.addWidget(self.voice_mk_telop)
        l.addWidget(small_button("🔄 この声を作り直す（セリフや読み方を直したあと）", self.remake_voice))
        l.addWidget(big_button("🗑 この声を消す（テロップも）", self.delete_selected))
        yr = QHBoxLayout()
        yr.addWidget(small_button("📖 読み方の辞書", self.open_yomi))
        yr.addWidget(small_button("🔄 全部の声を作り直す", self.remake_all_voices))
        l.addLayout(yr)
        g = QGroupBox("全部の声")
        gl = QHBoxLayout(g)
        self.voice_gap = time_spin(10)
        self.voice_gap.setValue(0.3)
        gl.addWidget(QLabel("すき間"))
        gl.addWidget(self.voice_gap)
        gl.addWidget(small_button("そろえて並べ直す", self.rearrange_voices))
        l.addWidget(g)
        l.addStretch()
        self.voice_text.textEdited.connect(self.on_voice_edit)
        self.voice_start.valueChanged.connect(self.on_voice_edit)
        self.voice_vol.valueChanged.connect(self.on_voice_edit)
        self.voice_cast.currentIndexChanged.connect(self.on_voice_cast)
        self.voice_face.currentIndexChanged.connect(self.on_voice_face)
        return w

    def _page_telop(self):
        w = QWidget()
        l = QVBoxLayout(w)
        l.addWidget(title_label("テロップ"))
        self.tp_text = QPlainTextEdit()
        self.tp_text.setFixedHeight(70)
        self.tp_text.setPlaceholderText("ここに文字を入れる（改行もできます）")
        l.addWidget(self.tp_text)
        self.tp_link = QWidget()
        lk = QHBoxLayout(self.tp_link)
        lk.setContentsMargins(0, 0, 0, 0)
        lk.addWidget(note_label("🔗 声とつながっています（時間は声と一緒に動きます）"), 1)
        lk.addWidget(small_button("切り離す", self.unlink_telop))
        l.addWidget(self.tp_link)
        f = QFormLayout()
        self.tp_start = time_spin()
        self.tp_end = time_spin()
        self.tp_pos = QComboBox()
        self.tp_pos.addItems(["下", "上", "真ん中"])
        self.tp_align = QComboBox()
        self.tp_align.addItems(["まん中", "左はし", "右はし"])
        self.tp_size = QSpinBox()
        self.tp_size.setRange(16, 240)
        self.tp_size.setKeyboardTracking(False)
        self.tp_color = QPushButton()
        self.tp_outline = QPushButton()
        self.tp_box = QCheckBox("うしろに半透明の帯")
        self.tp_color.clicked.connect(lambda: self.pick_color("color"))
        self.tp_outline.clicked.connect(lambda: self.pick_color("outline"))
        f.addRow("出る時間", self.tp_start)
        f.addRow("消える時間", self.tp_end)
        f.addRow("場所", self.tp_pos)
        f.addRow("横の場所", self.tp_align)
        f.addRow("大きさ", self.tp_size)
        cr = QHBoxLayout()
        cr.addWidget(self.tp_color)
        cr.addWidget(QLabel("ふち"))
        cr.addWidget(self.tp_outline)
        f.addRow("文字の色", cr)
        f.addRow("", self.tp_box)
        l.addLayout(f)
        tip = QLabel("プレビューの文字をつかんで、好きな場所へ動かせます。"
                     "セリフのテロップは全部いっしょに動きます（1つだけ動かすときは Shift を押しながら）。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#9aa0a8;")
        l.addWidget(tip)
        l.addWidget(small_button("ドラッグでずらした分を元に戻す", self.reset_telop_shift))
        l.addWidget(big_button("🎨 この見た目を全部のテロップに", self.apply_style_all))
        l.addWidget(big_button("🗑 このテロップを消す", self.delete_selected))
        l.addStretch()
        self.tp_text.textChanged.connect(self.on_telop_edit)
        self.tp_start.valueChanged.connect(self.on_telop_edit)
        self.tp_end.valueChanged.connect(self.on_telop_edit)
        self.tp_pos.currentIndexChanged.connect(self.on_telop_edit)
        self.tp_align.currentIndexChanged.connect(self.on_telop_edit)
        self.tp_size.valueChanged.connect(self.on_telop_edit)
        self.tp_box.toggled.connect(self.on_telop_edit)
        return w

    def _page_bgm(self):
        w = QWidget()
        l = QVBoxLayout(w)
        l.addWidget(title_label("BGM"))
        self.bgm_name = note_label("")
        l.addWidget(self.bgm_name)
        f = QFormLayout()
        self.bgm_vol = QSlider(Qt.Orientation.Horizontal)
        self.bgm_vol.setRange(0, 100)
        self.bgm_vol_label = QLabel()
        vr = QHBoxLayout()
        vr.addWidget(self.bgm_vol, 1)
        vr.addWidget(self.bgm_vol_label)
        self.bgm_fade = time_spin(30)
        self.bgm_duck = QCheckBox("声の間は BGM を小さくする")
        self.bgm_credit = QLineEdit()
        self.bgm_credit.setPlaceholderText("例：BGM：曲名 / 作曲者（サイト名）")
        self.bgm_credit.editingFinished.connect(self.on_bgm_credit)
        f.addRow("音量", vr)
        f.addRow("最後のフェードアウト", self.bgm_fade)
        f.addRow("", self.bgm_duck)
        f.addRow("クレジット", self.bgm_credit)
        l.addLayout(f)
        l.addWidget(note_label("動画の長さに合わせて自動でくり返し、最後は小さくなって終わります。\n"
                               "※ YouTube では、使ってよい音源（著作権フリーなど）を選んでください。"))
        l.addWidget(big_button("🎵 登録した BGM から選ぶ", self.choose_bgm))
        l.addWidget(big_button("🎵 この曲を登録する（次から選ぶだけ）", self.register_current_bgm))
        # 途中で曲を切り替える
        self.bgm_parts_label = note_label("")
        l.addWidget(self.bgm_parts_label)
        l.addWidget(big_button("🔀 いまの位置から、ほかの曲に切り替える", self.add_bgm_part))
        self.bgm_parts_clear = big_button("↩ 曲の切り替えをなくす（1 曲だけにする）", self.clear_bgm_parts)
        l.addWidget(self.bgm_parts_clear)
        l.addWidget(big_button("🗑 BGM を外す", self.delete_selected))
        l.addStretch()
        self.bgm_vol.valueChanged.connect(self.on_bgm_edit)
        self.bgm_fade.valueChanged.connect(self.on_bgm_edit)
        self.bgm_duck.toggled.connect(self.on_bgm_edit)
        return w

    def _page_cast(self):
        w = QWidget()
        l = QVBoxLayout(w)
        l.addWidget(title_label("🧍 キャラ（話す人）"))
        f = QFormLayout()
        self.cs_name = QLineEdit()
        self.cs_name.setPlaceholderText("例：ずんだもん")
        self.cs_voice = QLabel()
        self.cs_voice.setWordWrap(True)
        cr = QHBoxLayout()
        self.cs_color = QPushButton()
        self.cs_outline = QPushButton()
        self.cs_color.clicked.connect(lambda: self.pick_cast_color("color"))
        self.cs_outline.clicked.connect(lambda: self.pick_cast_color("outline"))
        cr.addWidget(self.cs_color)
        cr.addWidget(QLabel("ふち"))
        cr.addWidget(self.cs_outline)
        f.addRow("名前", self.cs_name)
        f.addRow("声", self.cs_voice)
        f.addRow("テロップの色", cr)
        self.ch_close = QLabel()
        self.ch_close.setWordWrap(True)
        self.ch_open = QLabel()
        self.ch_open.setWordWrap(True)
        r1 = QHBoxLayout()
        r1.addWidget(self.ch_close, 1)
        r1.addWidget(small_button("選ぶ", lambda: self.pick_chara_image("path")))
        r1.addWidget(small_button("なし", lambda: self.set_chara_attr("path", "")))
        r2 = QHBoxLayout()
        r2.addWidget(self.ch_open, 1)
        r2.addWidget(small_button("選ぶ", lambda: self.pick_chara_image("path_open")))
        r2.addWidget(small_button("なし", lambda: self.set_chara_attr("path_open", "")))
        f.addRow("口を閉じた絵", r1)
        f.addRow("口を開けた絵", r2)
        self.cs_credit = QLineEdit()
        self.cs_credit.setPlaceholderText("例：立ち絵：○○さん（概要欄に入ります）")
        self.cs_credit.editingFinished.connect(self.on_cast_credit)
        f.addRow("クレジット", self.cs_credit)
        self.ch_pos = QComboBox()
        self.ch_pos.addItems(["右下", "左下", "真ん中下"])
        self.ch_size = QSlider(Qt.Orientation.Horizontal)
        self.ch_size.setRange(20, 110)
        self.ch_size_label = QLabel()
        sr = QHBoxLayout()
        sr.addWidget(self.ch_size, 1)
        sr.addWidget(self.ch_size_label)
        self.ch_flip = QCheckBox("左右反転")
        self.ch_sens = QSlider(Qt.Orientation.Horizontal)
        self.ch_sens.setRange(1, 10)
        self.ch_sens_label = QLabel()
        se = QHBoxLayout()
        se.addWidget(self.ch_sens, 1)
        se.addWidget(self.ch_sens_label)
        self.ch_dx = QSlider(Qt.Orientation.Horizontal)
        self.ch_dx.setRange(-90, 90)
        self.ch_dx_label = QLabel()
        rx = QHBoxLayout()
        rx.addWidget(QLabel("←"))
        rx.addWidget(self.ch_dx, 1)
        rx.addWidget(QLabel("→"))
        rx.addWidget(self.ch_dx_label)
        self.ch_dy = QSlider(Qt.Orientation.Horizontal)
        self.ch_dy.setRange(-60, 80)
        self.ch_dy_label = QLabel()
        ry = QHBoxLayout()
        ry.addWidget(QLabel("↑"))
        ry.addWidget(self.ch_dy, 1)
        ry.addWidget(QLabel("↓"))
        ry.addWidget(self.ch_dy_label)
        rr = QHBoxLayout()
        rr.addStretch()
        rr.addWidget(small_button("ずらしを元に戻す", self.reset_chara_shift))
        f.addRow("場所", self.ch_pos)
        f.addRow("左右にずらす", rx)
        f.addRow("上下にずらす", ry)
        f.addRow("", rr)
        f.addRow("大きさ", sr)
        f.addRow("", self.ch_flip)
        f.addRow("口パクの感度", se)
        l.addLayout(f)
        l.addWidget(note_label(
            "このキャラの声（台本で「名前：」を付けた行）のときだけ口が動き、テロップもこの色になります。\n"
            "生成 AI の絵は「白い背景」などの単色で作ると、🪄で背景をきれいに消せます。"))
        l.addWidget(big_button("🪄 1枚の絵から口パク・まばたきを作る", self.make_rig))
        self.rig_label = note_label("")
        l.addWidget(self.rig_label)
        l.addWidget(big_button("📚 登録した立ち絵から選ぶ", self.pick_from_library))
        l.addWidget(big_button("📚 この立ち絵を登録する（次から選ぶだけ）", self.register_cast_chara))
        l.addWidget(big_button("🪄 背景を透明にする", self.chara_transparent))
        l.addWidget(big_button("🎨 テロップの色をこのキャラの声に反映", self.apply_cast_colors))
        self.ch_focus = QCheckBox("話している人を目立たせる（ほかのキャラを少し暗く・話し始めにぴょこっと）")
        self.ch_focus.setToolTip("キャラが 2 人以上のときに、だれが話しているかわかりやすくします（動画全体の設定）")
        self.ch_focus.toggled.connect(self.on_focus)
        l.addWidget(self.ch_focus)
        l.addWidget(big_button("▶ このキャラの声から再生", self.play_first_voice))
        l.addWidget(big_button("＋ キャラを追加", self.add_cast))
        l.addWidget(big_button("🗑 このキャラを外す", self.delete_selected))
        l.addStretch()
        self.cs_name.editingFinished.connect(self.on_cast_name)
        self.ch_pos.currentIndexChanged.connect(self.on_chara_edit)
        self.ch_size.valueChanged.connect(self.on_chara_edit)
        self.ch_dx.valueChanged.connect(self.on_chara_edit)
        self.ch_dy.valueChanged.connect(self.on_chara_edit)
        self.ch_flip.toggled.connect(self.on_chara_edit)
        self.ch_sens.valueChanged.connect(self.on_chara_edit)
        return w

    def _page_overlay(self):
        w = QWidget()
        l = QVBoxLayout(w)
        self.ov_title = title_label("✨ 重ね")
        l.addWidget(self.ov_title)
        self.ov_name = note_label("")
        l.addWidget(self.ov_name)
        f = QFormLayout()
        self.ov_start = time_spin()
        self.ov_end = time_spin()
        self.ov_x = QSlider(Qt.Orientation.Horizontal)
        self.ov_x.setRange(0, 100)
        self.ov_y = QSlider(Qt.Orientation.Horizontal)
        self.ov_y.setRange(0, 100)
        self.ov_scale = QSlider(Qt.Orientation.Horizontal)
        self.ov_scale.setRange(5, 100)
        self.ov_vol = QSlider(Qt.Orientation.Horizontal)
        self.ov_vol.setRange(0, 100)
        self.ov_zoom = QSlider(Qt.Orientation.Horizontal)
        self.ov_zoom.setRange(110, 400)
        self.ov_zoom_label = QLabel()
        zr = QWidget()
        zl = QHBoxLayout(zr)
        zl.setContentsMargins(0, 0, 0, 0)
        zl.addWidget(self.ov_zoom, 1)
        zl.addWidget(self.ov_zoom_label)
        f.addRow("始まり", self.ov_start)
        f.addRow("終わり", self.ov_end)
        f.addRow("横の位置（左↔右）", self.ov_x)
        f.addRow("縦の位置（上↔下）", self.ov_y)
        f.addRow("大きさ", self.ov_scale)
        f.addRow("音量", self.ov_vol)
        f.addRow("拡大の倍率", zr)
        self.ov_form = f
        l.addLayout(f)
        self.ov_note = note_label("")
        l.addWidget(self.ov_note)
        l.addWidget(big_button("▶ ここから再生", self.play_from_selected))
        l.addWidget(big_button("🗑 消す", self.delete_selected))
        l.addStretch()
        for wdg in (self.ov_x, self.ov_y, self.ov_scale, self.ov_vol, self.ov_zoom):
            wdg.valueChanged.connect(self.on_overlay_edit)
        self.ov_start.valueChanged.connect(self.on_overlay_edit)
        self.ov_end.valueChanged.connect(self.on_overlay_edit)
        return w

    # ================================================================
    # プロジェクト全体
    # ================================================================
    def set_project(self, p, path=""):
        self.proj = p
        self.path = path
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._loading = True
        for name, (w, h) in RESOLUTIONS.items():
            if (w, h) == (p.width, p.height):
                self.res_combo.setCurrentText(name)
        self._loading = False
        self.engine.set_project(p)
        self.timeline.set_project(p)
        self.engine.seek(0)
        self.select("", -1)
        self.dirty = False
        self.after_change(mark=False)

    def push_undo(self, key=None):
        """変更の直前に呼ぶ。key が同じ連続変更（スライダーなど）は 1 回にまとめる"""
        now = time.monotonic()
        if key is not None and key == self._undo_key and now - self._undo_time < 1.5:
            self._undo_time = now
            return
        self._undo_key, self._undo_time = key, now
        self.undo_stack.append(json.dumps(self.proj.to_dict()))
        del self.undo_stack[:-100]
        self.redo_stack.clear()
        self._update_undo_actions()

    def _restore(self, data):
        kind, idx = self.sel
        p = Project.from_dict(json.loads(data))
        self.proj = p
        self.engine.proj = p
        self.timeline.set_project(p)
        n = {"clip": len(p.clips), "voice": len(p.voices), "telop": len(p.telops),
             "bgm": 1 if p.bgm.path else 0, "chara": len(p.casts), "overlay": len(p.overlays)}.get(kind, 0)
        if 0 <= idx < n:
            self.select(kind, idx)
        else:
            self.select("", -1)
        self._undo_key = None
        self.after_change()

    def undo(self):
        if not self.undo_stack:
            return
        self.redo_stack.append(json.dumps(self.proj.to_dict()))
        self._restore(self.undo_stack.pop())

    def redo(self):
        if not self.redo_stack:
            return
        self.undo_stack.append(json.dumps(self.proj.to_dict()))
        self._restore(self.redo_stack.pop())

    def _update_undo_actions(self):
        self.undo_act.setEnabled(bool(self.undo_stack))
        self.redo_act.setEnabled(bool(self.redo_stack))

    def after_change(self, mark=True):
        """何かを変えたあとに呼ぶ：表示をそろえる"""
        if mark:
            self.dirty = True
        self.timeline.relayout()
        for c in self.proj.clips:          # 重い動画は先に軽いコピーを作り始める
            if c.kind == "video":
                self.proxy.get(c.path)
        self.engine.refresh()
        self.total_label.setText(f"全体 {fmt_time(self.proj.total_length())}")
        self.on_tick(self.engine.t)
        self._update_undo_actions()
        self.update_title()
        if self.sel[0] and not self._loading:
            self.fill_panel()

    def update_title(self):
        name = os.path.basename(self.path) if self.path else "無題"
        self.setWindowTitle(f"{'● ' if self.dirty else ''}{name} — {APP_NAME} {__version__}")

    # ================================================================
    # 選択と右側の表示
    # ================================================================
    def select(self, kind, idx):
        self.sel = (kind, idx)
        self.timeline.set_selection(kind, idx)
        self.panel.setCurrentIndex({"clip": 1, "voice": 2, "telop": 3, "bgm": 4, "chara": 5,
                                    "overlay": 6}.get(kind, 0))
        self.fill_panel()

    def on_timeline_select(self, kind, idx):
        self.select(kind, idx)
        if kind == "telop":
            tp = self.proj.telops[idx]
            if not (tp.start <= self.engine.t < tp.end) and not self.engine.playing:
                self.engine.seek(tp.start + 0.01)

    def cur(self):
        kind, idx = self.sel
        lst = {"clip": self.proj.clips, "voice": self.proj.voices, "telop": self.proj.telops,
               "chara": self.proj.casts, "overlay": self.proj.overlays}.get(kind)
        if lst is not None and 0 <= idx < len(lst):
            return lst[idx]
        if kind == "bgm" and self.proj.bgm.path:
            return self.proj.bgm
        return None

    def fill_panel(self):
        kind, _ = self.sel
        obj = self.cur()
        if obj is None:
            if kind:
                self.sel = ("", -1)
                self.panel.setCurrentIndex(0)
            return
        self._loading = True
        try:
            if kind == "clip":
                c = obj
                img = c.kind == "image"
                self.clip_title.setText("🖼 画像" if img else "🎬 動画")
                self.clip_name.setText(os.path.basename(c.path))
                self.clip_form.setRowVisible(self.clip_in, not img)
                self.clip_form.setRowVisible(self.clip_out, not img)
                self.clip_form.setRowVisible(self.clip_img_len, img)
                self.clip_form.setRowVisible(self.clip_vol_row, not img)
                self.clip_form.setRowVisible(self.clip_duck, not img)
                self.clip_form.setRowVisible(self.clip_speed, not img)
                self.clip_speed.setValue(c.speed)
                self.clip_duck.blockSignals(True)
                self.clip_duck.setChecked(self.proj.duck_clips)
                self.clip_duck.blockSignals(False)
                self.clip_out.setMaximum(c.src_duration if not img else 36000)
                self.clip_in.setValue(c.in_s)
                self.clip_out.setValue(c.out_s)
                self.clip_img_len.setValue(c.length)
                self.clip_len.setText(fmt_time(c.length) + ("" if img else f"（元の長さ {fmt_time(c.src_duration)}）"))
                self.clip_vol.setEnabled(c.has_audio)
                self.clip_vol.setValue(int(round(min(1.0, c.volume) * 100)))
                self.clip_vol_label.setText(f"{self.clip_vol.value()}%" if c.has_audio else "音なし")
                self.clip_silence_btn.setVisible(not img)
                self.clip_zoom_btn.setVisible(not img)
            elif kind == "voice":
                v = obj
                self.voice_name.setText(os.path.basename(v.path))
                if self.voice_text.text() != v.text:
                    self.voice_text.setText(v.text)
                self.voice_start.setValue(v.start)
                self.voice_len.setText(fmt_time(v.length))
                self.voice_vol.setValue(int(round(min(1.0, v.volume) * 100)))
                self.voice_vol_label.setText(f"{self.voice_vol.value()}%")
                linked = any(t.voice_uid == v.uid for t in self.proj.telops)
                self.voice_mk_telop.setVisible(not linked)
                self.voice_cast.clear()
                for c in self.proj.casts:
                    self.voice_cast.addItem(c.name, c.name)
                if not self.proj.casts:
                    self.voice_cast.addItem("（キャラがまだいません）", "")
                cc = self.proj.cast_of_voice(v)
                self.voice_cast.setCurrentIndex(max(0, self.voice_cast.findData(cc.name if cc else "")))
                self.voice_cast.setEnabled(bool(self.proj.casts))
                self.fill_voice_faces(v, cc)
            elif kind == "telop":
                t = obj
                if self.tp_text.toPlainText() != t.text:
                    self.tp_text.setPlainText(t.text)
                linked = bool(t.voice_uid)
                self.tp_link.setVisible(linked)
                self.tp_start.setEnabled(not linked)
                self.tp_end.setEnabled(not linked)
                self.tp_start.setValue(t.start)
                self.tp_end.setValue(t.end)
                self.tp_pos.setCurrentIndex({"bottom": 0, "top": 1, "center": 2}.get(t.position, 0))
                self.tp_align.setCurrentIndex({"center": 0, "left": 1, "right": 2}.get(t.align, 0))
                self.tp_size.setValue(t.size)
                self._color_btn(self.tp_color, t.color)
                self._color_btn(self.tp_outline, t.outline)
                self.tp_box.setChecked(t.box)
            elif kind == "chara":
                ch = obj
                self.cs_name.setText(ch.name)
                self.cs_voice.setText(ch.style_label or "（台本の画面で選べます）")
                self._color_btn(self.cs_color, ch.color)
                self._color_btn(self.cs_outline, ch.outline)
                lib = "📚 登録した立ち絵の" if ch.lib_id else ""
                self.ch_close.setText((lib + "絵" if lib else os.path.basename(ch.path)) if ch.path else "（なし）")
                self.cs_credit.setText(ch.credit)
                from .rig import rig_ok
                self.rig_label.setText("✅ 1枚の絵から作った口パク・まばたきを使っています（口を開けた絵の代わり）"
                                       if rig_ok(ch.rig_dir) else "")
                self.ch_open.setText((lib + "絵" if lib else os.path.basename(ch.path_open)) if ch.path_open else "（なし）")
                self.ch_pos.setCurrentIndex({"right": 0, "left": 1, "center": 2}.get(ch.position, 0))
                self.ch_size.setValue(int(round(ch.size * 100)))
                self.ch_size_label.setText(f"{self.ch_size.value()}%")
                self.ch_flip.setChecked(ch.flip)
                self.ch_dx.setValue(int(round(ch.dx * 100)))
                self.ch_dy.setValue(int(round(ch.dy * 100)))
                self.ch_dx_label.setText(f"{self.ch_dx.value():+d}")
                self.ch_dy_label.setText(f"{self.ch_dy.value():+d}")
                self.ch_sens.setValue(ch.sens)
                self.ch_sens_label.setText(str(ch.sens))
                self.ch_focus.setChecked(bool(self.proj.focus))
            elif kind == "overlay":
                o = obj
                self.ov_title.setText({"image": "🖼 重ねる画像", "sound": "🔊 効果音", "zoom": "🔍 ズーム"}[o.kind])
                self.ov_name.setText(os.path.basename(o.path) if o.path else "")
                show = {"image": (self.ov_x, self.ov_y, self.ov_scale), "sound": (self.ov_vol,),
                        "zoom": (self.ov_x, self.ov_y, self.ov_zoom)}[o.kind]
                for wdg in (self.ov_x, self.ov_y, self.ov_scale, self.ov_vol):
                    self.ov_form.setRowVisible(wdg, wdg in show)
                self.ov_form.setRowVisible(self.ov_zoom.parentWidget(), o.kind == "zoom")
                self.ov_end.setEnabled(o.kind != "sound")
                self.ov_start.setValue(o.start)
                self.ov_end.setValue(o.end)
                self.ov_x.setValue(int(o.x * 100))
                self.ov_y.setValue(int(o.y * 100))
                self.ov_scale.setValue(int(o.scale * 100))
                self.ov_vol.setValue(int(min(1.0, o.volume) * 100))
                self.ov_zoom.setValue(int(o.zoom * 100))
                self.ov_zoom_label.setText(f"×{o.zoom:.1f}")
                self.ov_note.setText({
                    "image": "矢印・説明の画像・ロゴなどを、好きな時間だけ重ねられます。背景が透明な PNG がおすすめです。",
                    "sound": "効果音は「✨ 重ね」の横の「＋」→「効果音を入れる」で、入っている音か自分のファイルから選べます。",
                    "zoom": "画面録画の一部を大きく見せます。位置のスライダーで、大きくしたい場所に合わせてください。"
                            "始めと終わりはなめらかに動きます。"}[o.kind])
            elif kind == "bgm":
                b = obj
                self.bgm_name.setText(os.path.basename(b.path))
                self.bgm_vol.setValue(int(round(b.volume * 100)))
                self.bgm_vol_label.setText(f"{self.bgm_vol.value()}%")
                self.bgm_fade.setValue(b.fade_out)
                self.bgm_duck.setChecked(b.duck)
                from .bgmlib import credit_for
                self.bgm_credit.setText(b.credit or credit_for(b.path))
                self.show_bgm_parts()
        finally:
            self._loading = False

    @staticmethod
    def _color_btn(btn, col):
        btn.setText(col)
        fg = "#000" if QColor(col).lightness() > 128 else "#fff"
        btn.setStyleSheet(f"background:{col}; color:{fg}; padding:4px 10px;")

    # ================================================================
    # 再生
    # ================================================================
    def on_tick(self, t):
        self.timeline.set_playhead(t)
        self.time_label.setText(f"{fmt_time(t)} / {fmt_time(self.proj.total_length())}")
        if self.engine.playing:   # 再生中は赤い線が見えるようにスクロール
            x = int(self.timeline.x_of(t))
            bar = self.tl_scroll.horizontalScrollBar()
            vw = self.tl_scroll.viewport().width()
            if x > bar.value() + vw - 40 or x < bar.value() + 90:
                bar.setValue(max(0, x - 120))

    def on_playing(self, playing):
        self.play_btn.setText("⏸" if playing else "▶")

    def play_from_selected(self):
        obj = self.cur()
        if obj is not None and hasattr(obj, "start"):
            self.engine.seek(obj.start)
            self.engine.play()

    def on_zoom(self, v):
        self.timeline.pps = float(v)
        self.timeline.relayout()

    def on_resolution(self, name):
        if self._loading:
            return
        self.push_undo()
        self.proj.width, self.proj.height = RESOLUTIONS[name]
        self.engine.set_resolution(self.proj.width, self.proj.height)
        self.after_change()

    # ================================================================
    # 追加
    # ================================================================
    def _last_dir(self, key):
        return self.settings.value(f"dir/{key}", os.path.expanduser("~"))

    def _remember_dir(self, key, path):
        self.settings.setValue(f"dir/{key}", os.path.dirname(path))

    def add_files(self, files, row="", t=None):
        plans = [f for f in files if f.endswith(".json")]
        if plans:
            self.load_plan_file(plans[0])
            return
        zips = [f for f in files if f.lower().endswith(".zip")]
        if zips:
            self.open_material_zip(zips[0])
            return
        projects = [f for f in files if f.endswith(".kirihari")]
        if projects:
            self.open_project(projects[0])
            return
        if row == "chara":            # 立ち絵の行に画像を落とした → かんたん登録
            imgs = [f for f in files if ext(f) in IMAGE_EXT]
            if imgs:
                self.quick_register(imgs)
                files = [f for f in files if f not in imgs]
        clips = [f for f in files if ext(f) in VIDEO_EXT | IMAGE_EXT]
        voices = [f for f in files if ext(f) in VOICE_EXT]
        music = [f for f in files if ext(f) in AUDIO_EXT - VOICE_EXT]
        subs = [f for f in files if ext(f) == ".srt"]
        if row == "bgm" and voices and not music:      # BGM の行に wav を落とした
            music, voices = voices, []
        sub_at = 0.0
        if clips:
            before = {id(c) for c in self.proj.clips}
            self.add_clips(clips, at_time=t if row == "clip" else None)
            new_i = [i for i, c in enumerate(self.proj.clips) if id(c) not in before]
            if new_i:                                 # 字幕は、入れた動画の始まりに合わせる
                sub_at = sum(c.length for c in self.proj.clips[:new_i[0]])
            else:                                     # 動画を読めなかった
                subs = []
        elif t is not None:
            sub_at = t
        if subs:
            self.import_srt(subs, sub_at)
        if voices:
            self.add_voices(voices, at_time=t if row in ("voice", "telop") else None)
        if music:
            self.choose_bgm(music[0])

    def add_clips(self, files=None, at_time=None):
        if isinstance(files, bool):
            files = None
        if not files:
            files, _ = QFileDialog.getOpenFileNames(self, "動画・画像を選ぶ", self._last_dir("clip"), VIDEO_FILTER)
        if not files:
            return
        self._remember_dir("clip", files[0])
        new, bad = [], []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for f in files:
                if ext(f) in IMAGE_EXT:
                    new.append(Clip(f, kind="image", in_s=0, out_s=5, src_duration=0))
                    continue
                info = probe(f)
                if not info["has_video"] or info["duration"] <= 0:
                    bad.append(os.path.basename(f))
                    continue
                new.append(Clip(f, kind="video", in_s=0, out_s=info["duration"],
                                src_duration=info["duration"], has_audio=info["has_audio"]))
        finally:
            QApplication.restoreOverrideCursor()
        if bad:
            QMessageBox.warning(self, APP_NAME, "読み込めなかったファイル：\n" + "\n".join(bad))
        if not new:
            return
        self.push_undo()
        pos = len(self.proj.clips)
        if at_time is not None:  # 落とした場所に差し込む
            acc = 0.0
            for i, c in enumerate(self.proj.clips):
                if at_time < acc + c.length / 2:
                    pos = i
                    break
                acc += c.length
        self.proj.clips[pos:pos] = new
        self.select("clip", pos + len(new) - 1)
        self.after_change()

    def add_voices(self, files=None, at_time=None):
        if isinstance(files, bool):
            files = None
        if not files:
            files, _ = QFileDialog.getOpenFileNames(self, "声（VOICEVOX の .wav）を選ぶ", self._last_dir("voice"),
                                                    VOICE_FILTER)
        if not files:
            return
        self._remember_dir("voice", files[0])
        gap = self.voice_gap.value()
        if at_time is not None:
            start = at_time
        elif self.proj.voices:
            start = max(v.end for v in self.proj.voices) + gap
        else:
            start = 0.0
        self.push_undo()
        added = 0
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for f in sorted(files):
                info = probe(f)
                if info["duration"] <= 0:
                    continue
                v = Voice(f, start=round(start, 2), length=info["duration"], text=voicevox_text(f))
                self.proj.voices.append(v)
                added += 1
                if self.auto_telop.isChecked() and v.text:
                    self._telop_for_voice(v)
                start = v.end + gap
        finally:
            QApplication.restoreOverrideCursor()
        if not added:
            self.undo_stack.pop()
            self._update_undo_actions()
            return
        self.proj.telops.sort(key=lambda t: t.start)
        self.select("voice", len(self.proj.voices) - 1)
        self.after_change()

    def _telop_style(self):
        # セリフのテロップの見た目は、前のセリフのテロップに合わせる（見出しなどの文字はまねしない）
        said = [t for t in self.proj.telops if t.voice_uid]
        tmpl = said[-1] if said else None
        if tmpl is None and self._template_on():     # 最初のセリフは「いつもの設定」の見た目に
            from . import template
            ts = (template.load() or {}).get("telop")
            if ts:
                tmpl = Telop(**{k: ts[k] for k in template.TELOP_KEYS if k in ts})
        if tmpl is None:
            tmpl = self.proj.telops[-1] if self.proj.telops else Telop(box=False, size=60)
        return dict(position=tmpl.position, size=tmpl.size, color=tmpl.color, outline=tmpl.outline, box=tmpl.box,
                    dx=tmpl.dx, dy=tmpl.dy)

    def _telop_for_voice(self, v):
        st = self._telop_style()
        c = self.proj.cast_of_voice(v)
        if c is not None:
            st.update(color=c.color, outline=c.outline)
        t = Telop(text=v.text or "セリフ", start=v.start, end=v.end, voice_uid=v.uid, **st)
        self.proj.telops.append(t)
        return t

    def make_voice_telop(self):
        v = self.cur()
        if not isinstance(v, Voice):
            return
        self.push_undo()
        t = self._telop_for_voice(v)
        self.proj.telops.sort(key=lambda x: x.start)
        self.select("telop", self.proj.telops.index(t))
        self.after_change()

    def import_srt(self, files, offset=0.0):
        """字幕ファイル（.srt）を入れる。テロップとして入れるか、ずんだもんたちの声にするかを選ぶ。
        そらみ窓の「〇〇_テロップ.srt」（見出し）「〇〇_字幕.srt」（説明）など。"""
        from .srtvoice import SrtVoiceDialog
        from .voicevox import speakers
        parsed = []
        for f in files:
            try:
                items = parse_srt(f)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, APP_NAME, f"字幕ファイルを読めませんでした：{os.path.basename(f)}\n\n{exc}")
                continue
            parsed.append((f, items, "テロップ" in os.path.basename(f)))
        if not parsed:
            return
        try:
            styles = speakers()
        except Exception:  # noqa: BLE001  VOICEVOX が動いていない
            styles = []
        d = SrtVoiceDialog(self, "\n".join(os.path.basename(f) for f, _, _ in parsed),
                           sum(len(i) for _, i, _ in parsed), styles, self.proj.casts)
        if d.exec() != QDialog.DialogCode.Accepted or not d.choice:
            return
        self.push_undo()
        st = self._telop_style()
        n_tel = 0
        voice_rows = []
        for f, items, heading in parsed:
            as_voice = d.choice == "voice" and not (heading and d.keep_tel.isChecked() and len(parsed) > 1)
            if as_voice:
                voice_rows += items
                continue
            for s, e, text in items:
                kw = dict(st)
                if heading:                               # 見出しは上に大きく
                    kw.update(position="top", size=max(kw["size"], 72))
                else:                                     # 「字幕」はテロップより小さめに
                    kw.update(size=max(32, int(kw["size"] * 0.7)), position="bottom")
                self.proj.telops.append(Telop(text=text, start=round(offset + s, 2), end=round(offset + e, 2), **kw))
                n_tel += 1
        n_voice, err = 0, ""
        if voice_rows:
            n_voice, err = self._srt_to_voices(sorted(voice_rows), offset, d.speakers(), st)
        self.proj.telops.sort(key=lambda x: x.start)
        self.after_change()
        msg = []
        if n_voice:
            msg.append(f"声 {n_voice} 個")
        if n_tel:
            msg.append(f"テロップ {n_tel} 個")
        if msg:
            self.flash_hint("字幕ファイルから " + "・".join(msg) + " を入れました")
        if err:
            QMessageBox.warning(self, APP_NAME, err)

    def pick_srt(self):
        files, _ = QFileDialog.getOpenFileNames(self, "字幕ファイルを選ぶ", self._last_dir("clip"), "字幕 (*.srt)")
        if files:
            self.import_srt(files, 0.0)

    def _srt_to_voices(self, rows, offset, who, style=None):
        """字幕を順番に読み上げる。字幕の時間に入りきらないときは、少し速く読む"""
        from PySide6.QtWidgets import QProgressDialog
        from .busy import call
        from .plan import faster_wav
        from .voicevox import safe_name, synthesize, wav_length
        for name, sid, label in who:                      # 話す人のキャラを用意
            c = self.proj.cast_by_name(name)
            if c is None:
                c = self._new_cast(name, sid, label)
            elif c.style_id < 0:
                c.style_id, c.style_label = sid, label
        speed = float(self.settings.value("script/speed", 1.1))
        vd = self.voice_dir()
        os.makedirs(vd, exist_ok=True)
        prog = QProgressDialog("字幕を声にしています…", "やめる", 0, len(rows), self)
        prog.setWindowTitle(APP_NAME)
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        n, err = 0, ""
        stamp = time.strftime("%H%M%S")
        for i, (s, e, text) in enumerate(rows):
            if prog.wasCanceled():
                break
            prog.setValue(i)
            prog.setLabelText(f"{i + 1} / {len(rows)}：{text[:24]}")
            QApplication.processEvents()
            name, sid, _ = who[i % len(who)]
            say = text.replace("\n", "")
            try:
                wav = call(synthesize, say, sid, speed)
            except Exception as ex:  # noqa: BLE001
                err = f"VOICEVOX につながりませんでした。起動しているか確かめてください。\n{ex}"
                break
            path = os.path.join(vd, f"{stamp}_{i + 1:03d}_srt_{safe_name(name, 10)}_{safe_name(say)}.wav")
            with open(path, "wb") as f:
                f.write(wav)
            L = wav_length(path) or 1.0
            room = (e - s) - 0.1
            if L > room > 0.5:                            # 字幕の時間に収まるよう、1.25 倍まで速く
                fp = faster_wav(path, min(1.25, L / room))
                if fp:
                    path, L = fp, wav_length(fp) or L / min(1.25, L / room)
            v = Voice(path, start=round(offset + s, 2), length=L, text=text, cast=name)
            self.proj.voices.append(v)
            t = self._telop_for_voice(v)
            if style:                                     # 見出しの見た目は引きつがない
                for k in ("position", "size", "box", "dx", "dy"):
                    if k in style:
                        setattr(t, k, style[k])
            n += 1
        prog.close()
        return n, err

    def add_telop(self, at=None):
        if isinstance(at, bool):
            at = None
        t0 = round(self.engine.t if at is None else at, 2)
        self.push_undo()
        t = Telop(text="テロップ", start=t0, end=t0 + 3, **self._telop_style())
        self.proj.telops.append(t)
        self.proj.telops.sort(key=lambda x: x.start)
        self.select("telop", self.proj.telops.index(t))
        self.after_change()
        self.engine.seek(t0 + 0.01)
        self.tp_text.setFocus()
        self.tp_text.selectAll()

    def choose_bgm(self, path=None):
        if isinstance(path, bool):
            path = None
        from .bgmlib import BgmLibraryDialog, credit_for
        if not path:
            d = BgmLibraryDialog(self)
            if d.exec() != QDialog.DialogCode.Accepted:
                return
            path = d.chosen["path"] if d.chosen else d.picked_file
        if not path:
            return
        self._remember_dir("bgm", path)
        self.push_undo()
        self.proj.bgm.path = path
        self.proj.bgm.credit = credit_for(path)
        self.select("bgm", 0)
        self.after_change()

    def show_bgm_parts(self):
        parts = sorted(self.proj.bgm.parts or [], key=lambda p: float(p.get("start", 0)))
        if not parts:
            self.bgm_parts_label.setText("途中で曲を変えたいときは、タイムラインで切り替えたい所に動かしてから、"
                                         "下のボタンを押してください。")
            self.bgm_parts_clear.setEnabled(False)
            return
        rows = [f"・{fmt_time(float(p.get('start', 0)))[:-3]} から："
                + (os.path.splitext(os.path.basename(p['path']))[0] if p.get("path") else "（音なし）")
                for p in parts]
        self.bgm_parts_label.setText("途中での曲の切り替え：\n" + "\n".join(rows))
        self.bgm_parts_clear.setEnabled(True)

    def add_bgm_part(self):
        from .bgmlib import BgmLibraryDialog, credit_for
        if not self.proj.bgm.path:
            QMessageBox.information(self, APP_NAME, "先に、はじめの曲を選んでください。")
            return
        t = round(self.engine.t, 2)
        if t < 0.5:
            QMessageBox.information(self, APP_NAME, "タイムラインで、曲を切り替えたい所に動かしてから押してください。")
            return
        d = BgmLibraryDialog(self)
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        path = d.chosen["path"] if d.chosen else d.picked_file
        if not path:
            return
        self.push_undo()
        b = self.proj.bgm
        b.parts = [p for p in (b.parts or []) if abs(float(p.get("start", 0)) - t) > 0.3]
        b.parts.append({"start": t, "path": path, "volume": b.volume, "credit": credit_for(path)})
        b.parts.sort(key=lambda p: float(p.get("start", 0)))
        self.after_change()
        self.fill_panel()

    def clear_bgm_parts(self):
        if not self.proj.bgm.parts:
            return
        self.push_undo()
        self.proj.bgm.parts = []
        self.after_change()
        self.fill_panel()

    # ================================================================
    # 立ち絵
    # ================================================================
    def quick_register(self, files=None, chara="", use_now=True):
        """立ち絵のかんたん登録（画像を落とすだけ）。登録したら、今の動画のキャラにも付ける"""
        from .quickreg import QuickRegisterDialog
        if not isinstance(files, list) or not files:
            files, _ = QFileDialog.getOpenFileNames(self, "立ち絵の画像を選ぶ（何枚でも）", self._last_dir("chara"),
                                                    CHARA_FILTER)
            if not files:
                return []
        self._remember_dir("chara", files[0])
        from .psdtachie import expand_psd
        files, rigs = expand_psd(self, files)
        if not files:
            return []
        d = QuickRegisterDialog(self, files, chara=chara, use_now=use_now, rigs=rigs)
        if d.exec() != QDialog.DialogCode.Accepted or not d.entries:
            return []
        if d.use_now.isChecked():
            self.push_undo()
            last = None
            for e in d.entries:
                c = self.proj.cast_by_name(e["chara"]) or self._new_cast(e["chara"], use_library=False)
                self._apply_entry(c, e)
                last = c
            self.after_change()
            if last is not None:
                self.select("chara", self.proj.casts.index(last))
        self.flash_hint(f"立ち絵を {len(d.entries)} 個登録しました。次からは、台本の名前が同じなら自動で付きます")
        return d.entries

    def add_cast(self, path=None, path_open=None, name=None):
        """キャラ（話す人）を追加。登録した立ち絵から選ぶ"""
        if isinstance(path, bool):
            path = None
        if isinstance(path_open, bool):
            path_open = None
        if isinstance(name, bool):
            name = None
        if path is None and name is None:
            from .library import LibraryDialog
            dlg = LibraryDialog(self)
            if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.chosen:
                return
            e = dlg.chosen
            self.push_undo()
            c = self.proj.cast_by_name(e["chara"]) or self._new_cast(e["chara"], use_library=False)
            self._apply_entry(c, e)
            self.select("chara", self.proj.casts.index(c))
            self.after_change()
            return
        if path is None:
            if name is None:
                default = "ずんだもん" if not self.proj.casts else ("めたん" if len(self.proj.casts) == 1 else
                                                                     f"キャラ{len(self.proj.casts) + 1}")
                name, ok = QInputDialog.getText(self, "キャラを追加", "名前（台本の「名前：」と同じにします）", text=default)
                if not ok or not name.strip():
                    return
                name = name.strip()
            path, _ = QFileDialog.getOpenFileName(self, f"{name} の立ち絵：口を閉じた絵（なければキャンセル）",
                                                  self._last_dir("chara"), CHARA_FILTER)
            if path and path.lower().endswith(".psd"):
                self._remember_dir("chara", path)
                from .psdtachie import psd_tachie
                r = psd_tachie(self, path)
                if r is None:
                    return
                self.push_undo()
                c = self._new_cast(name)
                c.path, c.path_open = r["path"], ""
                c.rig, c.rig_dir, c.blink, c.blink_every = r["rig"], r["rig_dir"], r["blink"], r["blink_every"]
                self.select("chara", self.proj.casts.index(c))
                self.after_change()
                return
            if path:
                self._remember_dir("chara", path)
                r = QMessageBox.question(self, APP_NAME, "口を開けた絵もありますか？\n（あると声に合わせて口パクします）",
                                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                if r == QMessageBox.StandardButton.Yes:
                    path_open, _ = QFileDialog.getOpenFileName(self, "口を開けた絵を選ぶ", os.path.dirname(path),
                                                               IMAGE_FILTER)
        if path:
            res = self.make_transparent(path, path_open, ask=True)
            if res is None:
                return
            path, path_open = res
        self.push_undo()
        c = self._new_cast(name or f"キャラ{len(self.proj.casts) + 1}")
        c.path, c.path_open = path or "", path_open or ""
        self.select("chara", self.proj.casts.index(c))
        self.after_change()

    def _new_cast(self, name, style_id=-1, style_label="", use_library=True):
        n = len(self.proj.casts)
        col, out = CAST_COLORS[n % len(CAST_COLORS)]
        c = Cast(name=name, style_id=style_id, style_label=style_label, color=col, outline=out,
                 position=CAST_POSITIONS[n % 2])
        self.proj.casts.append(c)
        if use_library:   # 登録した立ち絵に同じキャラ名があれば、自動で付ける
            from .library import find_by_chara
            e = find_by_chara(name)
            if e:
                self._apply_entry(c, e)
        if self._template_on():   # いつもの設定に同じキャラがいれば、場所・大きさ・色などをそろえる
            from . import template
            look = template.cast_look(template.load(), name)
            if look:
                template.apply_cast(c, look)
        return c

    # ---- 段の「＋」 ----
    def on_row_add(self, row, gpos):
        if row == "chara":
            m = QMenu(self)
            m.addAction("📚 登録した立ち絵から選ぶ", lambda *_: self.add_cast())
            m.addAction("📥 画像を選んで、かんたん登録", lambda *_: self.quick_register())
            m.exec(gpos)
            return
        if row == "clip":
            self.add_clips()
        elif row == "voice":
            self.voice_menu.exec(gpos)
        elif row == "telop":
            self.add_telop()
        elif row == "overlay":
            self.ov_menu.exec(gpos)
        elif row == "chara":
            self.add_cast()
        elif row == "bgm":
            self.choose_bgm()

    # ---- 投稿パック ----
    def make_post_pack(self, video=None):
        from .pack import find_thumb, make_pack
        P = self.proj
        if not isinstance(video, str):
            video = P.post.get("video_file", "")
        if not video or not os.path.exists(video):
            video, _ = QFileDialog.getOpenFileName(self, "書き出した動画を選ぶ", self.settings.value(
                "dir/export", os.path.expanduser("~")), "動画 (*.mp4)")
            if not video:
                return
        title = (P.post.get("title") or "").strip()
        if not title:
            title, ok = QInputDialog.getText(self, APP_NAME, "動画のタイトル（「投稿の準備」でも決められます）：",
                                             text=os.path.splitext(os.path.basename(video))[0])
            if not ok:
                return
            P.post["title"] = title
        thumb = find_thumb(P, os.path.getmtime(video) - 3 * 86400)
        if not thumb:
            ans = QMessageBox.question(self, APP_NAME, "サムネイル画像が見つかりませんでした。\n"
                                       "画像を選びますか？（「いいえ」なら、サムネイルなしでまとめます）")
            if ans == QMessageBox.StandardButton.Yes:
                thumb, _ = QFileDialog.getOpenFileName(self, "サムネイル画像を選ぶ", os.path.dirname(video),
                                                       "画像 (*.jpg *.jpeg *.png)")
        try:
            folder, has_thumb = make_pack(P, video, title, P.post, thumb or "")
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"投稿パックを作れませんでした：{e}")
            return
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setText("📦 投稿パックができました。\n\n" + folder + "\n\n"
                    "動画・" + ("サムネイル・" if has_thumb else "") + "タイトル・概要欄・チャプター・字幕・"
                    "上げ方の説明が入っています。「YouTubeへの上げ方.txt」の順にやれば投稿できます。")
        b_open = box.addButton("フォルダを開く", QMessageBox.ButtonRole.ActionRole)
        b_yt = box.addButton("YouTube Studio を開く", QMessageBox.ButtonRole.ActionRole)
        box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is b_open:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        elif box.clickedButton() is b_yt:
            QDesktopServices.openUrl(QUrl("https://studio.youtube.com"))

    # ---- かざり窓へ渡す ----
    def send_to_kazari(self):
        from .kazari import KAZARI_DIR, KAZARI_URL, kazari_exe, make_kazari, open_in_kazari
        P = self.proj
        if not P.clips:
            QMessageBox.information(self, APP_NAME, "先に動画や画像を入れてください。")
            return
        self.engine.pause()
        default = P.post.get("thumb_text") or P.post.get("subject") or (P.chapters[0].title if P.chapters else "")
        text, ok = QInputDialog.getMultiLineText(
            self, APP_NAME, "赤い線の場面の絵と立ち絵を、かざり窓に送ります。\n"
            "サムネイルに入れる文字（2 行くらいが見やすいです）：", default)
        if not ok:
            return
        P.post["thumb_text"] = text
        name = os.path.splitext(os.path.basename(self.path))[0] if self.path else "動画"
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            path, has_bg = make_kazari(P, self.engine.t, text.strip(), name)
        except OSError as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, APP_NAME, f"作れませんでした：{e}")
            return
        QApplication.restoreOverrideCursor()
        if open_in_kazari(path):
            self.flash_hint("かざり窓で開きました。仕上げてから、かざり窓で書き出してください")
            return
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setText("かざり窓が入っていないようです。\n\n"
                    "かざり窓を入れると、このファイルをそのまま開けます：\n" + path)
        b_get = box.addButton("かざり窓を入手する", QMessageBox.ButtonRole.ActionRole)
        b_dir = box.addButton("フォルダを開く", QMessageBox.ButtonRole.ActionRole)
        box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is b_get:
            QDesktopServices.openUrl(QUrl(KAZARI_URL))
        elif box.clickedButton() is b_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(KAZARI_DIR))

    # ---- 最後に入れる映像（毎回同じしめくくりの映像） ----
    def _outro(self):
        """登録した「最後に入れる映像」→ {"path", "in_s", "out_s"} か None"""
        p = self.settings.value("outro/path", "")
        if not p:
            return None
        return {"path": p, "in_s": float(self.settings.value("outro/in", 0.0)),
                "out_s": float(self.settings.value("outro/out", 0.0))}

    def _is_outro(self, c, o=None):
        o = o or self._outro()
        return bool(o) and c.path == o["path"] and abs(c.in_s - o["in_s"]) < 0.05

    def register_outro(self):
        """最後に入れる映像を決める（ファイルから選ぶか、いま選んでいる映像の切り出した部分）"""
        cur = self.cur()
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        o = self._outro()
        now = f"\n\nいまの登録：{os.path.basename(o['path'])}" if o else ""
        box.setText("動画の一番最後に毎回入れる映像（しめくくりの映像）を登録します。" + now)
        b_file = box.addButton("ファイルから選ぶ", QMessageBox.ButtonRole.ActionRole)
        b_cur = None
        if isinstance(cur, Clip):
            b_cur = box.addButton("いま選んでいる映像（切った長さのまま）", QMessageBox.ButtonRole.ActionRole)
        b_del = box.addButton("登録を消す", QMessageBox.ButtonRole.DestructiveRole) if o else None
        box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        btn = box.clickedButton()
        st = self.settings
        if btn is b_file:
            f, _ = QFileDialog.getOpenFileName(self, "最後に入れる映像を選ぶ", self._last_dir("clip"), VIDEO_FILTER)
            if not f:
                return False
            if ext(f) in IMAGE_EXT:
                st.setValue("outro/path", f)
                st.setValue("outro/in", 0.0)
                st.setValue("outro/out", 5.0)
            else:
                info = probe(f)
                if not info["has_video"] or info["duration"] <= 0:
                    QMessageBox.warning(self, APP_NAME, "この映像は読み込めませんでした。")
                    return False
                st.setValue("outro/path", f)
                st.setValue("outro/in", 0.0)
                st.setValue("outro/out", info["duration"])
        elif b_cur is not None and btn is b_cur:
            st.setValue("outro/path", cur.path)
            st.setValue("outro/in", cur.in_s)
            st.setValue("outro/out", cur.out_s)
        elif b_del is not None and btn is b_del:
            st.remove("outro/path")
            self.flash_hint("最後に入れる映像の登録を消しました")
            return False
        else:
            return False
        o = self._outro()
        self.flash_hint(f"「{os.path.basename(o['path'])}」を最後に入れる映像にしました"
                        f"（{fmt_time(o['out_s'] - o['in_s'])}）。「✨ 重ね」の横の「＋」→「🎞 最後に入れる映像を付ける」で付けられます")
        return True

    def _hold_for_voices(self, P):
        """声が映像より長いとき、最後の絵で止めてすき間をうめる"""
        gap = P.total_length() - P.video_length()
        if gap <= 0.05 or not P.clips:
            return
        from .auto import last_frame
        from .endscreen import END_DIR
        c = P.clips[-1]
        os.makedirs(END_DIR, exist_ok=True)
        png = os.path.join(END_DIR, f"hold_{time.strftime('%Y%m%d_%H%M%S')}_{len(P.clips)}.png")
        if c.kind == "image":
            png = c.path
        elif not last_frame(c.path, max(0.0, c.out_s - 0.1), png):
            return
        P.clips.append(Clip(png, kind="image", in_s=0, out_s=round(gap, 3)))

    def add_outro(self, quiet=False):
        o = self._outro()
        if o is None:
            if not self.register_outro():
                return
            o = self._outro()
        if not os.path.exists(o["path"]):
            QMessageBox.warning(self, APP_NAME, f"登録した映像が見つかりません：\n{o['path']}\n\n"
                                "「🎞 最後に入れる映像を登録する」で選び直してください。")
            return
        P = self.proj
        self.push_undo()
        # もう付いていたら付け直す（二重にならないように）
        while P.clips and self._is_outro(P.clips[-1], o):
            P.clips.pop()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._hold_for_voices(P)
            if ext(o["path"]) in IMAGE_EXT:
                clip = Clip(o["path"], kind="image", in_s=0, out_s=max(0.5, o["out_s"]))
            else:
                info = probe(o["path"])
                end = o["out_s"] if o["out_s"] > o["in_s"] else info["duration"]
                clip = Clip(o["path"], kind="video", in_s=o["in_s"], out_s=min(end, info["duration"]),
                            src_duration=info["duration"], has_audio=info["has_audio"])
        finally:
            QApplication.restoreOverrideCursor()
        P.clips.append(clip)
        self.select("clip", len(P.clips) - 1)
        self.after_change()
        self.engine.seek(P.clip_offset(len(P.clips) - 1) + 0.05)
        if not quiet:
            self.flash_hint("最後に入れる映像を付けました")

    # ---- 終わりの画面 ----
    def add_end_screen(self):
        from .endscreen import END_DIR, EndDialog, last_scene_image, make_image
        P = self.proj
        if not (P.clips or P.voices):
            QMessageBox.information(self, APP_NAME, "先に動画や声を入れてから付けてください。")
            return
        d = EndDialog(self)
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        self.push_undo()
        # 前に付けた終わりの画面があれば、付け直す
        old = [i for i, c in enumerate(P.clips) if os.path.basename(c.path).startswith("end_")
               and c.path.startswith(END_DIR)]
        last = len(P.clips) - 1
        if last >= 0 and self._is_outro(P.clips[last]):
            last -= 1
        if old and old[-1] == last:
            t_old = P.clip_offset(old[-1])
            P.clips.pop(old[-1])
            ends = [v for v in P.voices if v.start >= t_old - 0.01 and os.path.basename(v.path).startswith("end_")]
            for v in ends:
                P.voices.remove(v)
                P.telops = [t for t in P.telops if t.voice_uid != v.uid]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            bg = last_scene_image(P, self.workdir) if d.bg.currentIndex() == 0 else None
            W, H = P.width, P.height
            stamp = time.strftime("%Y%m%d_%H%M%S")
            # 声が映像より長いときは、最後の絵で止めてから終わりの画面にする
            gap = P.total_length() - P.video_length()
            if gap > 0.05 and bg is not None and not bg.isNull():
                hold = os.path.join(END_DIR, f"hold_{stamp}.png")
                os.makedirs(END_DIR, exist_ok=True)
                bg.scaled(W, H, Qt.AspectRatioMode.KeepAspectRatio,
                          Qt.TransformationMode.SmoothTransformation).save(hold)
                P.clips.append(Clip(hold, kind="image", in_s=0, out_s=round(gap, 3)))
            png = make_image(W, H, bg, d.title.text().strip() or "見てくれてありがとう！",
                             os.path.join(END_DIR, f"end_{stamp}.png"))
            t0 = P.video_length()
            P.clips.append(Clip(png, kind="image", in_s=0, out_s=float(d.length.value())))
            # 最後に入れる映像が付いていたら、それはいちばん最後のままにする
            if len(P.clips) >= 2 and self._is_outro(P.clips[-2]):
                end_clip = P.clips.pop()
                outro = P.clips.pop()
                t0 = P.video_length()
                P.clips += [end_clip, outro]
            err = ""
            if d.say.isChecked() and d.line.text().strip() and P.casts:
                cast = P.casts[min(d.who.currentIndex(), len(P.casts) - 1)]
                if cast.style_id < 0:
                    err = f"{cast.name} の VOICEVOX の声が決まっていないので、セリフは付けませんでした。"
                else:
                    from .busy import call
                    from .voicevox import synthesize, wav_length
                    try:
                        wav = call(synthesize, d.line.text().strip(), cast.style_id,
                                   float(self.settings.value("script/speed", 1.1)))
                        vd = self.voice_dir()
                        os.makedirs(vd, exist_ok=True)
                        vp = os.path.join(vd, f"end_{stamp}.wav")
                        with open(vp, "wb") as f:
                            f.write(wav)
                        v = Voice(vp, start=round(t0 + 0.6, 2), length=wav_length(vp) or 2.0,
                                  text=d.line.text().strip(), cast=cast.name)
                        P.voices.append(v)
                        self._telop_for_voice(v)
                    except Exception as e:  # noqa: BLE001
                        err = f"VOICEVOX につながらなかったので、セリフは付けませんでした。\n{e}"
        finally:
            QApplication.restoreOverrideCursor()
        P.telops.sort(key=lambda x: x.start)
        self.after_change()
        self.engine.seek(t0 + 0.5)
        if err:
            QMessageBox.information(self, APP_NAME, err)
        self.flash_hint("終わりの画面を付けました。YouTube Studio の「終了画面」で、枠に合わせて動画と登録ボタンを置いてください")

    # ---- いつもの設定 ----
    def _template_on(self):
        from . import template
        return template.exists() and self.settings.value("template/auto", True, type=bool)

    def show_template(self):
        from . import template
        QMessageBox.information(self, APP_NAME, "⭐ いつもの設定\n\n" + template.summary(template.load()))

    def save_template(self):
        from . import template
        if not (self.proj.casts or self.proj.bgm.path or self.proj.telops):
            QMessageBox.information(self, APP_NAME, "キャラ・BGM・テロップを入れてから保存してください。")
            return
        d = template.make(self.proj)
        if QMessageBox.question(self, APP_NAME, "今の動画の、次の設定を「いつもの設定」として覚えます。\n\n"
                                + template.summary(d) + "\n\nよろしいですか？") != QMessageBox.StandardButton.Yes:
            return
        try:
            template.save(self.proj)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"保存できませんでした：{e}")
            return
        self.act_tpl_auto.setChecked(True)
        self.flash_hint("「いつもの設定」を保存しました。次の動画から自動で使います")

    def apply_template(self, quiet=False):
        """いつもの設定を今の動画に当てはめる"""
        from . import template
        d = template.load()
        if not d:
            if not quiet:
                QMessageBox.information(self, APP_NAME, "まだ「いつもの設定」を保存していません。\n"
                                        "気に入った動画で「⭐ いつもの設定」→「今の設定を保存」を押してください。")
            return
        if not quiet:
            self.push_undo()
        P = self.proj
        if not quiet or not (P.clips or P.voices):
            for name, (w, h) in RESOLUTIONS.items():
                if (w, h) == (d.get("width"), d.get("height")):
                    P.width, P.height = w, h
                    self._loading = True
                    self.res_combo.setCurrentText(name)
                    self._loading = False
                    self.engine.set_resolution(w, h)
        for c in P.casts:
            look = template.cast_look(d, c.name)
            if look:
                template.apply_cast(c, look)
        if not P.casts and d.get("casts") and quiet:
            for look in d["casts"]:
                c = self._new_cast(look["name"])
                template.apply_cast(c, look)
        ts = d.get("telop")
        if ts:
            for t in P.telops:
                if t.voice_uid:
                    for k in template.TELOP_KEYS:
                        if k in ts:
                            setattr(t, k, ts[k])
            for t in P.telops:     # 話す人の色は保つ
                c = P.cast_of_voice(next((v for v in P.voices if v.uid == t.voice_uid), None)) \
                    if t.voice_uid else None
                if c is not None:
                    t.color, t.outline = c.color, c.outline
        template.apply_bgm(P, d)
        self.after_change(mark=not quiet)
        if not quiet:
            self.flash_hint("「いつもの設定」を当てはめました")

    @staticmethod
    def _apply_entry(c, e):
        from .library import credit_text
        c.path, c.path_open = e["path"], e.get("path_open", "")
        c.credit = credit_text(e)
        c.lib_id = e["id"]
        c.rig, c.rig_dir = dict(e.get("rig") or {}), e.get("rig_dir", "")
        c.blink, c.blink_every = e.get("blink", True), e.get("blink_every", 4.0)

    def make_rig(self):
        from .rig import build_rig
        c = self.cur()
        if not isinstance(c, Cast):
            return
        if not c.path:
            QMessageBox.information(self, APP_NAME, "先に「口を閉じた絵」を選んでください。")
            return
        r = build_rig(self, c.path, c.rig, c.blink, c.blink_every)
        if r is None:
            return
        self.push_undo()
        c.rig, c.rig_dir = r["rig"], r["rig_dir"]
        c.blink, c.blink_every = r["blink"], r["blink_every"]
        if r.get("path"):      # PSD から作り直したときは、ふだんの顔の絵も変わる
            c.path = r["path"]
        if c.lib_id:   # 登録した立ち絵にも覚えておく（次から作り直さなくてよい）
            from .library import update
            kw = dict(rig=c.rig, rig_dir=c.rig_dir, blink=c.blink, blink_every=c.blink_every)
            if r.get("path"):
                kw["path"] = r["path"]
            update(c.lib_id, **kw)
        self.after_change()
        self.flash_hint("口パク・まばたきを作りました。▶ で再生して確かめてください")

    def pick_from_library(self):
        from .library import LibraryDialog
        c = self.cur()
        if not isinstance(c, Cast):
            return
        dlg = LibraryDialog(self, for_cast=c)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen:
            self.push_undo()
            self._apply_entry(c, dlg.chosen)
            self.after_change()

    def register_cast_chara(self):
        from .library import RegisterDialog
        c = self.cur()
        if not isinstance(c, Cast):
            return
        d = RegisterDialog(self, chara=c.name)
        d.path, d.path_open = c.path, c.path_open
        d.credit.setText(c.credit)
        d.show_paths()
        if d.exec() == QDialog.DialogCode.Accepted:
            if c.rig_dir and d.result_entry["path"] and c.path == d.path:
                from .library import update
                update(d.result_entry["id"], rig=c.rig, rig_dir=c.rig_dir, blink=c.blink, blink_every=c.blink_every)
                d.result_entry.update(rig=c.rig, rig_dir=c.rig_dir, blink=c.blink, blink_every=c.blink_every)
            self.push_undo()
            self._apply_entry(c, d.result_entry)
            self.after_change()
            self.flash_hint("立ち絵を登録しました。次からは「🧍 キャラ」の横の「＋」で選ぶだけで使えます")

    def on_cast_credit(self):
        c = self.cur()
        if self._loading or not isinstance(c, Cast) or self.cs_credit.text() == c.credit:
            return
        self.push_undo()
        c.credit = self.cs_credit.text().strip()
        if c.lib_id:   # 登録した立ち絵のクレジットも直す
            from .library import update
            update(c.lib_id, credit=c.credit, url="")
        self.after_change()

    def on_cast_name(self):
        c = self.cur()
        if not isinstance(c, Cast) or self._loading:
            return
        new = self.cs_name.text().strip()
        if not new or new == c.name:
            return
        if self.proj.cast_by_name(new):
            QMessageBox.information(self, APP_NAME, "同じ名前のキャラがもういます。")
            self.cs_name.setText(c.name)
            return
        self.push_undo()
        for v in self.proj.voices:
            if v.cast == c.name:
                v.cast = new
        c.name = new
        self.after_change()

    def pick_cast_color(self, which):
        c = self.cur()
        if not isinstance(c, Cast):
            return
        col = QColorDialog.getColor(QColor(getattr(c, which)), self, "テロップの色")
        if col.isValid():
            self.push_undo()
            setattr(c, which, col.name())
            self._recolor_cast(c)
            self.after_change()

    def _recolor_cast(self, c):
        for t in self.proj.telops:
            v = self.proj.voice_by_uid(t.voice_uid) if t.voice_uid else None
            if v is not None and self.proj.cast_of_voice(v) is c:
                t.color, t.outline = c.color, c.outline

    def apply_cast_colors(self):
        c = self.cur()
        if isinstance(c, Cast):
            self.push_undo()
            self._recolor_cast(c)
            self.after_change()

    def fill_voice_faces(self, v, cast):
        """声の「表情」の選び方：同じキャラの登録した立ち絵"""
        from . import library
        cb = self.voice_face
        cb.blockSignals(True)
        cb.clear()
        cb.addItem("（ふだんの絵）", "")
        if cast is not None:
            items = library.load()
            base = next((e for e in items if e.get("id") == cast.lib_id), None)
            charas = {cast.name} | ({base["chara"]} if base and base.get("chara") else set())
            same = [e for e in items if any((e.get("chara") or "").startswith(x) for x in charas if x)]
            for e in same:
                if e.get("id") == cast.lib_id:
                    continue
                cb.addItem(e.get("label") or e.get("chara") or "立ち絵", e["id"])
            for fid, f in (cast.faces or {}).items():     # ほかのキャラ名で登録した絵を使っている
                if cb.findData(fid) < 0:
                    cb.addItem(f.get("label") or "表情", fid)
            cb.addItem("ほかの登録した立ち絵から選ぶ…", "__pick__")
        k = cb.findData(getattr(v, "face", "") or "")
        cb.setCurrentIndex(max(0, k))
        cb.setEnabled(cast is not None)
        cb.blockSignals(False)

    def on_voice_face(self):
        if self._loading:
            return
        v = self.cur()
        if not isinstance(v, Voice):
            return
        c = self.proj.cast_of_voice(v)
        if c is None:
            return
        fid = self.voice_face.currentData()
        from . import library
        from .looks import add_face
        if fid == "__pick__":
            from .library import LibraryDialog
            dlg = LibraryDialog(self)
            if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.chosen:
                self.fill_voice_faces(v, c)
                return
            entry = dlg.chosen
        else:
            entry = next((e for e in library.load() if e.get("id") == fid), None) if fid else None
        self.push_undo()
        if entry is None and fid and fid in (c.faces or {}):
            v.face = fid
        else:
            v.face = add_face(c, entry) if entry else ""
        self.after_change()
        self.fill_voice_faces(v, c)

    def on_focus(self, on):
        if self._loading or bool(self.proj.focus) == bool(on):
            return
        self.push_undo()
        self.proj.focus = bool(on)
        self.after_change()

    def on_voice_cast(self):
        if self._loading:
            return
        v = self.cur()
        if not isinstance(v, Voice) or not self.proj.casts:
            return
        name = self.voice_cast.currentData()
        if name is None or name == v.cast:
            return
        self.push_undo()
        v.cast = name
        c = self.proj.cast_of_voice(v)
        for t in self.proj.telops:
            if t.voice_uid == v.uid and c is not None:
                t.color, t.outline = c.color, c.outline
        self.after_change()

    def make_transparent(self, path, path_open=None, ask=True, parent=None):
        """背景が透明でなければ、透明にした PNG を作る。戻り値 (path, path_open)、やめたら None
        parent：開いている画面（その上に出す。後ろに隠れないように）"""
        par = parent or self
        img = QImage(path)
        if img.isNull():
            QMessageBox.warning(par, APP_NAME, "画像を読み込めませんでした。")
            return None
        if ask:
            if has_transparent_edge(img):
                return path, path_open
            r = QMessageBox.question(
                par, APP_NAME, "この絵は背景が透明ではありません。\n背景を自動で消して、立ち絵にしますか？\n"
                "（生成 AI で白い背景などで作った絵に向いています）",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return path, path_open
        dlg = BgRemoveDialog(par, path)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return path, path_open
        tol, holes = dlg.settings()
        outs = []
        try:
            out = output_path(path)
            dlg.result.save(out, "PNG")
            outs.append(out)
            if path_open:
                oi = QImage(path_open)
                if not oi.isNull() and not has_transparent_edge(oi):
                    o2 = output_path(path_open)
                    remove_bg(oi, tol, holes).save(o2, "PNG")
                    path_open = o2
                    outs.append(o2)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"保存できませんでした：\n{e}")
            return None
        self.flash_hint("背景を透明にした絵を保存しました：" + "、".join(os.path.basename(o) for o in outs))
        return outs[0], path_open

    def chara_transparent(self):
        ch = self.cur()
        if not isinstance(ch, Cast) or not ch.path:
            return
        res = self.make_transparent(ch.path, ch.path_open, ask=False)
        if res is None or res == (ch.path, ch.path_open):
            return
        self.push_undo()
        ch.path, ch.path_open = res[0], res[1] or ""
        self.after_change()

    def pick_chara_image(self, attr):
        path, _ = QFileDialog.getOpenFileName(self, "画像を選ぶ", self._last_dir("chara"),
                                              CHARA_FILTER if attr == "path" else IMAGE_FILTER)
        if path and path.lower().endswith(".psd"):
            self._remember_dir("chara", path)
            if attr != "path":
                QMessageBox.information(self, APP_NAME, "PSD は「口を閉じた絵」のほうで選んでください。\n"
                                        "PSD の口のレイヤーから、口パクの絵を自動で作ります。")
                return
            from .psdtachie import psd_tachie
            r = psd_tachie(self, path)
            if r is None:
                return
            self.set_chara_attr("path", r["path"])
            c = self.cur()
            if isinstance(c, Cast):
                c.path_open = ""
                c.rig, c.rig_dir, c.blink, c.blink_every = r["rig"], r["rig_dir"], r["blink"], r["blink_every"]
                self.after_change()
            return
        if path:
            self._remember_dir("chara", path)
            img = QImage(path)
            if not img.isNull() and not has_transparent_edge(img):
                res = self.make_transparent(path, None, ask=True)
                if res is None:
                    return
                path = res[0]
            self.set_chara_attr(attr, path)

    def set_chara_attr(self, attr, value):
        c = self.cur()
        if not isinstance(c, Cast):
            return
        self.push_undo()
        setattr(c, attr, value)
        if attr == "path":
            c.lib_id = ""      # 自分で絵を変えたら、登録した立ち絵とのつながりは外す
            c.rig, c.rig_dir = {}, ""   # 目と口の位置も変わるので、作った口パクも外す
        self.after_change()

    def on_chara_edit(self):
        ch = self.cur()
        if self._loading or not isinstance(ch, Cast):
            return
        self.push_undo(("chara", ch.uid))
        ch.position = ["right", "left", "center"][self.ch_pos.currentIndex()]
        ch.size = self.ch_size.value() / 100
        ch.flip = self.ch_flip.isChecked()
        ch.dx = self.ch_dx.value() / 100
        ch.dy = self.ch_dy.value() / 100
        self.ch_dx_label.setText(f"{self.ch_dx.value():+d}")
        self.ch_dy_label.setText(f"{self.ch_dy.value():+d}")
        ch.sens = self.ch_sens.value()
        self.after_change()

    def reset_chara_shift(self):
        ch = self.cur()
        if not isinstance(ch, Cast):
            return
        self.push_undo()
        ch.dx = ch.dy = 0.0
        self.after_change()
        self.select("chara", self.proj.casts.index(ch))

    def play_first_voice(self):
        c = self.cur()
        vs = [v for v in self.proj.voices if not isinstance(c, Cast) or self.proj.cast_of_voice(v) is c]
        if vs:
            v = min(vs, key=lambda x: x.start)
            self.engine.seek(v.start)
            self.engine.play()
        else:
            self.flash_hint("このキャラの声がまだありません。声の「＋」→「📜 台本から声を作る」で作ると口パクを確認できます")

    # ================================================================
    # 台本から声（VOICEVOX）
    # ================================================================
    def voice_dir(self):
        if self.path:
            base = os.path.splitext(self.path)[0] + "_声"
        else:
            vids = os.path.expanduser("~/ビデオ")
            root = vids if os.path.isdir(vids) else os.path.expanduser("~")
            base = os.path.join(root, "きりはり窓_声", time.strftime("%Y%m%d"))
        return base

    def open_script(self):
        from .voicevox import ScriptDialog
        self.engine.pause()
        dlg = ScriptDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.result:
            return
        self.apply_script(dlg.result)

    def apply_script(self, r, undo=True, quiet=False):
        P = self.proj
        if undo:
            self.push_undo()
        P.script = r["script"]
        # キャストをそろえる（声の種類も覚える）
        for name, (sid, label) in r["styles"].items():
            c = P.cast_by_name(name)
            if c is None:
                c = self._new_cast(name, sid, label)
            else:
                c.style_id, c.style_label = sid, label
        paths = {i: (path, L) for i, path, L in r["done"]}
        if r["at_playhead"]:
            t = self.engine.t
        else:
            t = max([v.end for v in P.voices], default=-r["gap"]) + r["gap"]
            t = max(0.0, t)
        first = True
        count = 0
        pending = []
        from . import library as _lib
        from .looks import add_face, find_entry
        lib_items = _lib.load()
        for i, it in enumerate(r["items"]):
            if it[0] == "chapter":
                if r["chapters"]:
                    pending.append(it[1])     # 次のセリフの始まりに置く
                continue
            if i not in paths:
                continue
            path, L = paths[i]
            if L <= 0:
                continue
            if it[3] and not first:     # 空いた行の間（ま）
                t += r["blank"] * it[3]
            v = Voice(path, start=round(t, 2), length=L, text=it[2], cast=it[1])
            face = it[4] if len(it) > 4 else ""
            if face:          # 「ずんだもん（おどろき）：」→ 登録した立ち絵の「おどろき」
                c_ = P.cast_by_name(it[1])
                if c_ is not None:
                    v.face = add_face(c_, find_entry(c_, face, lib_items))
            for title in pending:
                ct = 0.0 if first and t < 0.5 else v.start
                P.chapters = [c for c in P.chapters if abs(c.t - ct) > 0.05]
                P.chapters.append(Chapter(t=ct, title=title))
            pending = []
            P.voices.append(v)
            if r["telop"]:
                self._telop_for_voice(v)
            t = v.end + r["gap"]
            first = False
            count += 1
        P.chapters.sort(key=lambda c: c.t)
        P.telops.sort(key=lambda x: x.start)
        self.select("voice", len(P.voices) - 1) if P.voices else self.select("", -1)
        self.after_change()
        if quiet:
            return count
        msg = f"{count} 個の声を作って並べました。"
        if r.get("error"):
            msg += f"\n（途中で止まりました：{r['error']}）"
        if any(not c.path for c in P.casts):
            msg += "\n\n立ち絵がまだのキャラは、タイムラインの「🧍 キャラ」の行をクリックして絵を選べます。"
        QMessageBox.information(self, APP_NAME, msg)

    # ================================================================
    # 重ね（効果音・画像・ズーム）
    # ================================================================
    def _se_dir(self):
        d = os.path.join(AUTOSAVE_DIR, "se")
        os.makedirs(d, exist_ok=True)
        return d

    def builtin_sounds(self):
        """入っている効果音（初めて使うときに作る）"""
        defs = {
            "ピコン": "0.5*sin(2*PI*(1320+660*lt(t\\,0.07))*t)*exp(-12*t)",
            "ドン": "0.9*sin(2*PI*(90-50*t)*t)*exp(-6*t)",
            "キラーン": "0.35*(sin(2*PI*2093*t)+sin(2*PI*2637*t)+sin(2*PI*3136*t))*exp(-3*t)*(1+0.3*sin(2*PI*14*t))",
            "ブッブー": "0.4*sgn(sin(2*PI*150*t))*lt(mod(t\\,0.45)\\,0.3)",
            "シュッ": "0.5*(random(0)*2-1)*exp(-18*abs(t-0.12))",
            "ポン": "0.6*sin(2*PI*(520+300*exp(-30*t))*t)*exp(-14*t)",
        }
        lens = {"ピコン": 0.4, "ドン": 0.9, "キラーン": 1.2, "ブッブー": 0.9, "シュッ": 0.35, "ポン": 0.4}
        d = self._se_dir()
        out = {}
        for name, expr in defs.items():
            path = os.path.join(d, f"{name}.wav")
            if not os.path.exists(path):
                busy_run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-f", "lavfi",
                                "-i", f"aevalsrc={expr}:s=44100:d={lens[name]}", "-af", "afade=t=out:st="
                                f"{lens[name] - 0.05:.2f}:d=0.05", path], capture_output=True)
            if os.path.exists(path):
                out[name] = path
        return out

    def add_sound(self):
        sounds = self.builtin_sounds()
        menu = QMenu(self)
        for name, path in sounds.items():
            menu.addAction(f"🔊 {name}", lambda *_, p=path: self._add_sound_file(p))
        menu.addSeparator()
        menu.addAction("📁 自分のファイルから選ぶ…", lambda *_: self._add_sound_pick())
        menu.exec(QCursor.pos())

    def _add_sound_pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "効果音を選ぶ", self._last_dir("se"), AUDIO_FILTER)
        if path:
            self._remember_dir("se", path)
            self._add_sound_file(path)

    def _add_sound_file(self, path):
        L = probe(path)["duration"]
        if L <= 0:
            QMessageBox.warning(self, APP_NAME, "音を読み込めませんでした。")
            return
        t = round(self.engine.t, 2)
        self._add_overlay(Overlay(kind="sound", path=path, start=t, end=t + L, volume=0.8))

    def add_overlay_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "重ねる画像を選ぶ", self._last_dir("ov"), IMAGE_FILTER)
        if not path:
            return
        self._remember_dir("ov", path)
        t = round(self.engine.t, 2)
        self._add_overlay(Overlay(kind="image", path=path, start=t, end=t + 3, x=0.5, y=0.4, scale=0.35))

    def add_zoom(self):
        t = round(self.engine.t, 2)
        self._add_overlay(Overlay(kind="zoom", start=t, end=t + 3, x=0.5, y=0.5, zoom=1.6))
        self.flash_hint("ズームを入れました。右側の「横の位置」「縦の位置」で、大きくしたい場所に合わせてください")

    def _add_overlay(self, o):
        self.push_undo()
        self.proj.overlays.append(o)
        self.proj.overlays.sort(key=lambda x: x.start)
        self.select("overlay", self.proj.overlays.index(o))
        self.after_change()
        self.engine.seek(o.start + 0.01)

    def on_overlay_edit(self):
        if self._loading:
            return
        o = self.cur()
        if not isinstance(o, Overlay):
            return
        self.push_undo(("overlay", o.uid))
        L = o.end - o.start
        o.start = self.ov_start.value()
        o.end = o.start + L if o.kind == "sound" else max(self.ov_end.value(), o.start + 0.1)
        o.x, o.y = self.ov_x.value() / 100, self.ov_y.value() / 100
        o.scale = self.ov_scale.value() / 100
        o.volume = self.ov_vol.value() / 100
        o.zoom = self.ov_zoom.value() / 100
        self.ov_zoom_label.setText(f"×{o.zoom:.1f}")
        self.proj.overlays.sort(key=lambda x: x.start)
        self.sel = ("overlay", self.proj.overlays.index(o))
        self.timeline.set_selection(*self.sel)
        if not (o.start <= self.engine.t < o.end) and not self.engine.playing:
            self.engine.t = o.start + 0.01
        self.after_change()

    # ================================================================
    # チャプターと投稿の準備
    # ================================================================
    def add_chapter(self):
        t = round(self.engine.t, 2)
        title, ok = QInputDialog.getText(self, "チャプター", f"{fmt_time(t)[:-3]} からの見出し", text="")
        if not ok or not title.strip():
            return
        self.push_undo()
        self.proj.chapters = [c for c in self.proj.chapters if abs(c.t - t) > 0.05]
        self.proj.chapters.append(Chapter(t=t, title=title.strip()))
        self.proj.chapters.sort(key=lambda c: c.t)
        self.after_change()

    def rename_chapter(self, i):
        c = self.proj.chapters[i]
        title, ok = QInputDialog.getText(self, "チャプター", "見出し", text=c.title)
        if ok and title.strip():
            self.push_undo()
            c.title = title.strip()
            self.after_change()

    def delete_chapter(self, i):
        self.push_undo()
        del self.proj.chapters[i]
        self.after_change()

    # ================================================================
    # おまかせ編集・自動ズーム・ショート
    # ================================================================
    def open_auto(self):
        from .auto import AutoDialog
        self.engine.pause()
        dlg = AutoDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.params:
            return
        self.build_auto(dlg.params)

    def build_auto(self, prm):
        from .auto import build_clips
        P = self.proj
        prog = QProgressDialog("組み立てています…", None, 0, 0, self)
        prog.setWindowTitle("🪄 おまかせ編集")
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        prog.show()

        def step(text):
            prog.setLabelText(text)
            QApplication.processEvents()

        self.push_undo()
        try:
            if prm.get("synth"):
                step("声とテロップを並べています…")
                P.voices, P.telops, P.chapters = [], [], []
                self.apply_script(prm["synth"], undo=False, quiet=True)
            P.overlays = [o for o in P.overlays if not o.auto]
            work = os.path.join(AUTOSAVE_DIR, "auto")
            os.makedirs(work, exist_ok=True)
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                clips, zooms, secs = build_clips(P, prm["materials"], prm["cut_freeze"], prm["zoom"], work, step)
            finally:
                QApplication.restoreOverrideCursor()
            P.clips = clips
            P.overlays += zooms
            if prm["se"] and len(secs) > 1:
                se = self.builtin_sounds().get("シュッ")
                if se:
                    L = probe(se)["duration"] or 0.35
                    for a, _ in secs[1:]:
                        st = round(max(0.0, a - 0.15), 2)
                        P.overlays.append(Overlay(kind="sound", path=se, start=st, end=st + L, volume=0.6, auto=True))
            if prm.get("bgm"):
                P.bgm.path = prm["bgm"]
                P.bgm.duck = True
            P.overlays.sort(key=lambda o: o.start)
        finally:
            prog.reset()
        self.select("", -1)
        self.after_change()
        self.engine.seek(0)
        QMessageBox.information(
            self, APP_NAME,
            f"🪄 できました！\n\n声 {len(P.voices)} 個・映像 {len(P.clips)} 個・ズーム {len(zooms)} か所"
            f"・見出し {len(P.chapters)} 個（全体 {fmt_time(P.total_length())[:-3]}）\n\n"
            "スペースキーで再生して確かめてください。気になる所はタイムラインで手直しできます。\n"
            "やり直したいときは Ctrl+Z で元に戻せます。")

    def auto_zoom_clip(self):
        from .auto import motion_regions
        kind, idx = self.sel
        P = self.proj
        if kind != "clip" or P.clips[idx].kind != "video":
            self.flash_hint("ズームしたい画面録画を、タイムラインで選んでから押してください")
            return
        c = P.clips[idx]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            regs = motion_regions(c.path, c.in_s, c.out_s - c.in_s)
        finally:
            QApplication.restoreOverrideCursor()
        if not regs:
            QMessageBox.information(self, APP_NAME, "画面の一部だけが動いている所は見つかりませんでした。")
            return
        self.push_undo()
        off = P.clip_offset(idx)
        for zs, ze, zx, zy, z in regs:
            P.overlays.append(Overlay(kind="zoom", start=round(off + zs, 2), end=round(off + ze, 2), x=zx, y=zy,
                                      zoom=z, auto=True))
        P.overlays.sort(key=lambda o: o.start)
        self.after_change()
        QMessageBox.information(self, APP_NAME, f"{len(regs)} か所にズームを入れました。\n"
                                "「✨ 重ね」の行で、位置や時間を手直しできます。")

    def open_shorts(self):
        from .auto import ShortsDialog
        if not (self.proj.clips or self.proj.voices):
            QMessageBox.information(self, APP_NAME, "先に動画を作ってから使ってください。")
            return
        self.engine.pause()
        ShortsDialog(self).exec()

    # ================================================================
    # Claude と相談
    # ================================================================
    def open_help(self, topic="welcome"):
        if not isinstance(topic, str):
            topic = "welcome"
        from .help import HelpDialog
        if getattr(self, "_help", None) is None:
            self._help = HelpDialog(self, topic)
        else:
            self._help.open_topic(topic)
        self._help.show()
        self._help.raise_()
        self._help.activateWindow()

    def open_help_here(self):
        """F1：今選んでいるものに合わせたページを開く"""
        kind = self.sel[0]
        topic = {"clip": "timeline", "voice": "script", "telop": "telop", "bgm": "sound", "chara": "chara",
                 "overlay": "overlay"}.get(kind, "welcome")
        self.open_help(topic)

    def consult_help(self):
        box = QMessageBox(self)
        box.setWindowTitle("Claude と相談して作る")
        box.setText(
            "① 「📦 相談用の zip を作る」で、使いたい動画や画像を選びます。\n"
            "    動画を小さくした版・中身の一覧画像・説明書が入った zip ができます。\n\n"
            "② その zip を Claude に送って、「この素材で○○の動画を作りたい」と相談します。\n"
            "    Claude が台本と編集の指示が入った「編集指示.json」を作ってくれます。\n\n"
            "③ 「📥 Claude の編集指示を読み込む」で編集指示.json を選ぶと、\n"
            "    VOICEVOX で声を作り、その通りに組み立てます（VOICEVOX を起動しておいてください）。\n\n"
            "素材はファイル名で探します。元の動画のフォルダ（または元の素材の zip）を指定すれば、\n"
            "Claude に送った小さい版ではなく、元のきれいな動画が使われます。")
        a = box.addButton("📦 相談用の zip を作る", QMessageBox.ButtonRole.ActionRole)
        b = box.addButton("📥 編集指示を読み込む", QMessageBox.ButtonRole.ActionRole)
        box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() == a:
            self.consult_zip()
        elif box.clickedButton() == b:
            self.load_plan_file()

    def _material_roots(self):
        roots = self.settings.value("plan/roots", []) or []
        if isinstance(roots, str):
            roots = [roots]
        return [r for r in roots if os.path.isdir(r)]

    def _add_material_root(self, d):
        roots = [d] + [r for r in self._material_roots() if r != d]
        self.settings.setValue("plan/roots", roots[:10])

    def from_kiki_folder(self, folder=None):
        """きき窓が書き出したフォルダ（音声.mp3・台本.txt・概要欄.txt）から、勉強用の動画を作る"""
        from .kikimado import KikiDialog, build_project, check_folder
        if not isinstance(folder, str) or not folder:
            start = self.settings.value("dir/kiki", "")
            if not start or not os.path.isdir(start):
                k = os.path.expanduser("~/ビデオ/きき窓")
                start = k if os.path.isdir(k) else os.path.expanduser("~")
            folder = QFileDialog.getExistingDirectory(self, "きき窓で書き出したフォルダを選ぶ", start)
        if not folder:
            return
        ok, why = check_folder(folder)
        if not ok:
            from .kikimado import find_chapter_folders
            subs = find_chapter_folders(folder)
            if subs:
                r = QMessageBox.question(self, APP_NAME, f"このフォルダの中に、きき窓のフォルダが {len(subs)} 個あります。\n"
                                         "章ごとにまとめて書き出しますか？")
                if r == QMessageBox.StandardButton.Yes:
                    self.kiki_batch(folder)
                return
            QMessageBox.warning(self, APP_NAME, why)
            return
        self.settings.setValue("dir/kiki", os.path.dirname(folder.rstrip("/")))
        d = KikiDialog(self, folder)
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        opt = d.options()
        if (self.proj.clips or self.proj.voices) and not self.maybe_save():
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            p = build_project(folder, **opt)
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, APP_NAME, f"きき窓のフォルダから作れませんでした：\n{e}")
            return
        QApplication.restoreOverrideCursor()
        self.engine.pause()
        self.set_project(p)
        self.dirty = True
        self.after_change(mark=False)
        self.flash_hint(f"きき窓のフォルダから作りました（テロップ {len(p.telops)} 個・チャプター {len(p.chapters)} 個）。"
                        "▶ で確かめて、💾 で書き出せます")

    def kiki_batch(self, root=None):
        """親フォルダ（例：~/ビデオ/きき窓/日本国憲法）の中の章フォルダを、1 本ずつ続けて書き出す"""
        from .kikimado import KikiBatchDialog, find_chapter_folders
        if not tools_ok():
            QMessageBox.warning(self, APP_NAME, "ffmpeg が見つかりません。\nsudo apt install ffmpeg で入れてください。")
            return
        if not isinstance(root, str) or not root:
            start = self.settings.value("dir/kiki_root", "")
            if not start or not os.path.isdir(start):
                k = os.path.expanduser("~/ビデオ/きき窓")
                start = k if os.path.isdir(k) else os.path.expanduser("~")
            root = QFileDialog.getExistingDirectory(
                self, "章フォルダが入っているフォルダを選ぶ（例：日本国憲法）", start)
        if not root:
            return
        if not find_chapter_folders(root):
            QMessageBox.warning(self, APP_NAME, "このフォルダの中に、きき窓で書き出したフォルダ"
                                "（音声.mp3 と 台本.txt が入ったもの）が見つかりませんでした。")
            return
        self.settings.setValue("dir/kiki_root", os.path.dirname(root.rstrip("/")))
        d = KikiBatchDialog(self, root)
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        jobs = d.jobs()
        if not jobs:
            return
        self.engine.pause()
        gpu = None
        if self.settings.value("export/gpu", True, type=bool):
            from .gpu import detect
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                gpu = detect()
            finally:
                QApplication.restoreOverrideCursor()
        self._run_kiki_batch(jobs, gpu)

    def _run_kiki_batch(self, jobs, gpu):
        from .kikimado import build_project, write_description
        total_all = sum(max(1.0, j["secs"]) for j in jobs) or 1.0
        dlg = QProgressDialog("準備しています…", "中止", 0, 1000, self)
        dlg.setWindowTitle(APP_NAME)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        state = {"i": 0, "done_sec": 0.0, "ok": [], "ng": [], "t0": time.monotonic(), "gpu": gpu,
                 "stop": False}

        def finish():
            dlg.reset()
            took = int(time.monotonic() - state["t0"])
            lines = [f"✅ {os.path.basename(o)}" for o in state["ok"]]
            lines += [f"⚠ {os.path.basename(f)}：{why}" for f, why in state["ng"]]
            head = ("途中で中止しました。" if state["stop"] else "まとめて書き出しが終わりました！") + \
                f"（{took // 60}分{took % 60:02d}秒）\n\n"
            box = QMessageBox(self)
            box.setWindowTitle(APP_NAME)
            box.setText(head + "\n".join(lines[:30]) + ("\n…" if len(lines) > 30 else "")
                        + "\n\nそれぞれのフォルダに MP4 と「概要欄_目次つき.txt」があります。"
                        "\nYouTube では「非公開」か「限定公開」にしてアップロードしてください。")
            open_btn = box.addButton("フォルダを開く", QMessageBox.ButtonRole.ActionRole)
            box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == open_btn and jobs:
                subprocess.Popen(["xdg-open", os.path.dirname(jobs[0]["folder"].rstrip("/"))])

        def next_job():
            if state.get("finished"):
                return
            if state["stop"] or state["i"] >= len(jobs):
                state["finished"] = True
                finish()
                return
            j = jobs[state["i"]]
            name = os.path.basename(j["folder"].rstrip("/"))
            dlg.setLabelText(f"{state['i'] + 1} / {len(jobs)} 本目を書き出しています…\n{name}"
                             + (f"\n（{state['gpu']['label']}で速く書き出しています）" if state["gpu"] else ""))
            try:
                P = build_project(j["folder"], **j["opts"])
                work = tempfile.mkdtemp(dir=self.workdir)
                tmp_out = j["out"] + ".part.mp4"
                cmd, total = build_command(P, tmp_out, work, gpu=state["gpu"])
            except Exception as e:  # noqa: BLE001
                state["ng"].append((j["folder"], f"準備でエラー：{e}"))
                state["done_sec"] += max(1.0, j["secs"])
                state["i"] += 1
                QTimer.singleShot(0, next_job)
                return
            proc = QProcess(self)
            self.proc = proc
            log: list[str] = []

            def on_out():
                for line in bytes(proc.readAllStandardOutput()).decode(errors="ignore").splitlines():
                    if line.startswith(("out_time_us=", "out_time_ms=")):
                        try:
                            cur = min(total, int(line.split("=", 1)[1]) / 1e6) / max(total, 0.1) * max(1.0, j["secs"])
                            dlg.setValue(min(999, int((state["done_sec"] + cur) / total_all * 1000)))
                        except ValueError:
                            pass

            def on_err():
                log.append(bytes(proc.readAllStandardError()).decode(errors="ignore"))
                del log[:-30]

            def on_done(code, status):
                self.proc = None
                if state["stop"]:
                    try:
                        os.remove(tmp_out)
                    except OSError:
                        pass
                    QTimer.singleShot(0, next_job)
                    return
                if code != 0 and state["gpu"]:
                    state["gpu"] = None          # グラフィック機能でだめなら、ふつうの方法でこの章からやり直す
                    self.act_gpu.setChecked(False)
                    QTimer.singleShot(0, next_job)
                    return
                if code == 0:
                    try:
                        os.replace(tmp_out, j["out"])
                        write_description(P, j["folder"])
                        state["ok"].append(j["out"])
                    except OSError as e:
                        state["ng"].append((j["folder"], f"保存できませんでした：{e}"))
                else:
                    state["ng"].append((j["folder"], "書き出しに失敗：" + "".join(log)[-200:].strip()))
                    try:
                        os.remove(tmp_out)
                    except OSError:
                        pass
                state["done_sec"] += max(1.0, j["secs"])
                state["i"] += 1
                QTimer.singleShot(0, next_job)

            proc.readyReadStandardOutput.connect(on_out)
            proc.readyReadStandardError.connect(on_err)
            proc.finished.connect(on_done)
            state["proc"] = proc
            proc.start(cmd[0], cmd[1:])

        def on_cancel():
            state["stop"] = True
            pr = state.get("proc")
            if pr is not None and pr.state() != QProcess.ProcessState.NotRunning:
                pr.kill()

        dlg.canceled.connect(on_cancel)
        QTimer.singleShot(0, next_job)

    def from_soramado_script(self):
        """そらみ窓の台本（.txt）と録画から、①自動で作る か ②Claude に相談する"""
        script, _ = QFileDialog.getOpenFileName(self, "そらみ窓の台本を選ぶ", self._last_dir("plan"),
                                                "台本 (*.txt)")
        if not script:
            return
        self._remember_dir("plan", script)
        flt = "動画 (" + " ".join("*" + e for e in sorted(VIDEO_EXT)) + ")"
        video, _ = QFileDialog.getOpenFileName(self, "その台本で録った、そらみ窓の録画を選ぶ",
                                               self._last_dir("clip"), flt)
        if not video:
            return
        self._remember_dir("clip", video)
        self._add_material_root(os.path.dirname(video))
        box = QMessageBox(self)
        box.setWindowTitle("そらみ窓の台本から作る")
        box.setText("どちらで作りますか？\n\n"
                    "① 自動で作る：台本のセリフを、録画の声の位置に合わせて置きます。"
                    "すぐにでき、Claude を使いません。\n"
                    "　声は VOICEVOX で作り直し、録画の音は消します。立ち絵・BGM はいつもの設定から。\n\n"
                    "② Claude に相談する：台本と録画を入れた相談用 zip を作ります。"
                    "セリフを自由に書き直した、表情つきの編集指示を作ってもらえます。\n"
                    "　（①で作ったものも zip に入れるので、それを仕上げてもらうこともできます）")
        b1 = box.addButton("① 自動で作る", QMessageBox.ButtonRole.AcceptRole)
        b2 = box.addButton("② Claude に相談する", QMessageBox.ButtonRole.ActionRole)
        box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() not in (b1, b2):
            return
        from .plan import save_plan
        from .soratour import build_plan
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            plan, note = build_plan(script, video, lambda s: self.flash_hint(s))
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, APP_NAME, f"台本から作れませんでした：\n{e}")
            return
        QApplication.restoreOverrideCursor()
        out = os.path.join(os.path.dirname(video),
                           "編集指示_自動_" + os.path.splitext(os.path.basename(script))[0] + ".json")
        try:
            save_plan(plan, out)
        except OSError:
            out = os.path.join(self.voice_dir(), os.path.basename(out))
            save_plan(plan, out)
        if box.clickedButton() == b1:
            self.flash_hint(note)
            self.load_plan_file(out)
        else:
            self.consult_zip([video], extras={"台本/" + os.path.basename(script): script,
                                              "自動で作った編集指示.json": out})

    def consult_zip(self, files=None, extras=None):
        from .plan import make_consult_zip
        if not isinstance(files, list):
            files = None
        flt = "素材 (" + " ".join("*" + e for e in sorted(VIDEO_EXT | IMAGE_EXT | AUDIO_EXT)) + " *.txt)"
        if not files:
            files, _ = QFileDialog.getOpenFileNames(self, "Claude に見せたい素材を選ぶ（動画・画像・BGM・台本）",
                                                    self._last_dir("clip"), flt)
        if not files:
            return
        extras = dict(extras or {})
        for f in [f for f in files if f.lower().endswith(".txt")]:     # 台本も一緒に送れる
            extras["台本/" + os.path.basename(f)] = f
        files = [f for f in files if not f.lower().endswith(".txt")]
        if not files and not extras:
            return
        self._remember_dir("clip", files[0])
        for d in dict.fromkeys(os.path.dirname(f) for f in files):
            self._add_material_root(d)
        vids = os.path.expanduser("~/ビデオ")
        out_dir = os.path.join(vids if os.path.isdir(vids) else os.path.expanduser("~"), "きりはり窓_相談")
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, time.strftime("相談_%Y%m%d_%H%M.zip"))
        prog = QProgressDialog("相談用の zip を作っています…", None, 0, 0, self)
        prog.setWindowTitle("Claude と相談")
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        prog.show()

        def step(t):
            prog.setLabelText("相談用の zip を作っています…\n" + t)
            QApplication.processEvents()

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            man = make_consult_zip(files, out, step, extras)
        except Exception as e:
            QMessageBox.warning(self, APP_NAME, f"zip を作れませんでした：\n{e}")
            return
        finally:
            QApplication.restoreOverrideCursor()
            prog.reset()
        mb = os.path.getsize(out) / 1e6
        warn = ("\n\n⚠ 少し大きいので、送れないときは録画を短く分けるか、何回かに分けて作ってください。"
                if mb > 30 else "")
        box = QMessageBox(self)
        box.setWindowTitle("Claude と相談")
        box.setText(f"相談用の zip ができました（素材 {len(man)} 個・{mb:.1f} MB）。\n{out}\n\n"
                    "この zip を Claude に送って、作りたい動画のことを話してください。\n"
                    "例：「この画面録画で、Ubuntu の設定のしかたをずんだもんとめたんが説明する 3 分くらいの動画にしたい。"
                    "編集指示.json を作って」" + warn)
        ob = box.addButton("フォルダを開く", QMessageBox.ButtonRole.ActionRole)
        box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() == ob:
            subprocess.Popen(["xdg-open", out_dir])

    def open_material_zip(self, path=None):
        if isinstance(path, bool):
            path = None
        from .plan import extract_zip
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "素材の zip を選ぶ", self._last_dir("zip"), "zip (*.zip)")
        if not path:
            return None
        self._remember_dir("zip", path)
        vids = os.path.expanduser("~/ビデオ")
        root = os.path.join(vids if os.path.isdir(vids) else os.path.expanduser("~"), "きりはり窓_素材")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            dest = extract_zip(path, root)
        except Exception as e:
            QMessageBox.warning(self, APP_NAME, f"zip を開けませんでした：\n{e}")
            return None
        finally:
            QApplication.restoreOverrideCursor()
        self._add_material_root(dest)
        self.flash_hint(f"素材を展開しました：{dest}")
        return dest

    def load_plan_file(self, path=None):
        if isinstance(path, bool):
            path = None
        from .plan import PlanBuilder, PlanError, index_files, load_plan, needed_files
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Claude の編集指示ファイルを選ぶ", self._last_dir("plan"),
                                                  "編集指示 (*.json *.txt)")
        if not path:
            return
        self._remember_dir("plan", path)
        try:
            plan = load_plan(path)
        except PlanError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return
        roots = [os.path.dirname(path)] + self._material_roots() + \
            list(dict.fromkeys(os.path.dirname(c.path) for c in self.proj.clips))
        while True:
            files = index_files(roots)
            sounds = set(self.builtin_sounds())
            missing = [n for n in needed_files(plan) if n not in sounds and n not in files and n.lower() not in files]
            if not missing:
                break
            box = QMessageBox(self)
            box.setWindowTitle("編集指示")
            box.setText("この素材が見つかりません：\n" + "\n".join(missing[:12]) +
                        "\n\n元の素材が入っているフォルダか、素材の zip を選んでください。")
            bf = box.addButton("📁 フォルダを選ぶ", QMessageBox.ButtonRole.ActionRole)
            bz = box.addButton("📦 zip を選ぶ", QMessageBox.ButtonRole.ActionRole)
            bc = box.addButton("このまま作る", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            c = box.clickedButton()
            if c == bf:
                d = QFileDialog.getExistingDirectory(self, "素材のフォルダを選ぶ", self._last_dir("clip"))
                if d:
                    roots.insert(0, d)
                    self._add_material_root(d)
            elif c == bz:
                d = self.open_material_zip()
                if d:
                    roots.insert(0, d)
            elif c == bc:
                break
            else:
                return
        if self.proj.clips or self.proj.voices:
            r = QMessageBox.question(self, "編集指示", "今のタイムラインを、編集指示の内容で作り直します。\n"
                                     "（Ctrl+Z で元に戻せます）よろしいですか？",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return
        self.engine.pause()
        self._plan_builder = PlanBuilder(self, plan, files)
        self._plan_builder.done.connect(lambda msg: msg and QMessageBox.information(self, APP_NAME, msg))
        self._plan_builder.start()

    def open_post(self):
        from .post import PostDialog
        self.engine.pause()
        PostDialog(self).exec()

    # ================================================================
    # 無音・止まった所の自動カット
    # ================================================================
    def silence_cut(self):
        P = self.proj
        kind, idx = self.sel
        if kind != "clip" or not (0 <= idx < len(P.clips)) or P.clips[idx].kind != "video":
            i, _ = self.engine.clip_at(self.engine.t)
            if i is None or P.clips[i].kind != "video":
                self.flash_hint("切りたい動画を、下のタイムラインでクリックして選んでから押してください")
                return
            idx = i
            self.select("clip", idx)
        c = P.clips[idx]
        dlg = SilenceDialog(self, c.has_audio)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        mode, noise, min_dur, pad = dlg.values()
        args = detect_args(c.path, c.in_s, c.out_s - c.in_s, mode, noise, min_dur)
        prog = QProgressDialog("いらない所を探しています…", "中止", 0, 1000, self)
        prog.setWindowTitle(APP_NAME)
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        prog.setValue(0)
        proc = QProcess(self)
        err = []
        L = c.length

        def on_out():
            for line in bytes(proc.readAllStandardOutput()).decode(errors="ignore").splitlines():
                if line.startswith(("out_time_us=", "out_time_ms=")):
                    try:
                        prog.setValue(min(999, int(int(line.split("=", 1)[1]) / 1e6 / L * 1000)))
                    except ValueError:
                        pass

        def on_err():
            err.append(bytes(proc.readAllStandardError()).decode(errors="ignore"))

        def on_done(code, st):
            canceled = prog.wasCanceled()
            prog.reset()
            if canceled:
                return
            text = "".join(err)
            cuts = parse_detect(text, mode, L, min_dur)
            keep = keep_segments(cuts, L, pad)
            if code != 0 and not cuts:
                QMessageBox.warning(self, APP_NAME, "調べられませんでした。\n\n" + text[-800:])
                return
            removed = L - sum(e - s for s, e in keep)
            if not keep or removed < 0.1:
                QMessageBox.information(self, APP_NAME, "切れる所は見つかりませんでした。\n"
                                        "「静かさ」や「何秒以上」を変えてもう一度試してみてください。")
                return
            if idx >= len(self.proj.clips) or self.proj.clips[idx] is not c:
                return
            self.push_undo()
            new = []
            for s0, e0 in keep:
                n = copy.deepcopy(c)
                n.uid = new_uid()
                n.in_s, n.out_s = round(c.in_s + s0, 3), round(c.in_s + e0, 3)
                new.append(n)
            self.proj.clips[idx:idx + 1] = new
            self.select("clip", idx)
            self.after_change()
            QMessageBox.information(
                self, APP_NAME,
                f"{len(cuts)} か所を切りました。\n{fmt_time(L)} → {fmt_time(L - removed)}"
                f"（{removed:.1f} 秒短くなりました）\n\n気に入らなければ Ctrl+Z で元に戻せます。")

        proc.readyReadStandardOutput.connect(on_out)
        proc.readyReadStandardError.connect(on_err)
        proc.finished.connect(on_done)
        prog.canceled.connect(proc.kill)
        proc.start(args[0], args[1:])

    # ================================================================
    # 自動保存と復元
    # ================================================================
    def autosave(self):
        if not self.dirty:
            return
        try:
            os.makedirs(AUTOSAVE_DIR, exist_ok=True)
            self.proj.save(AUTOSAVE + ".tmp")
            os.replace(AUTOSAVE + ".tmp", AUTOSAVE)
            with open(AUTOSAVE_META, "w", encoding="utf-8") as f:
                json.dump({"path": self.path, "time": time.time()}, f, ensure_ascii=False)
        except OSError:
            pass

    def clear_autosave(self):
        for f in (AUTOSAVE, AUTOSAVE_META):
            try:
                os.remove(f)
            except OSError:
                pass

    def check_recover(self):
        if not os.path.exists(AUTOSAVE):
            return
        meta = {}
        try:
            with open(AUTOSAVE_META, encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            pass
        when = time.strftime("%m月%d日 %H:%M", time.localtime(meta.get("time", os.path.getmtime(AUTOSAVE))))
        name = os.path.basename(meta.get("path") or "") or "無題"
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"前回、保存しないまま終わった作業があります。\n（{name}・{when} の自動保存）\n\n続きから復元しますか？")
        yes = box.addButton("復元する", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("捨てる", QMessageBox.ButtonRole.DestructiveRole)
        box.exec()
        if box.clickedButton() == yes:
            try:
                p = Project.load(AUTOSAVE)
            except Exception as e:
                QMessageBox.warning(self, APP_NAME, f"復元できませんでした：\n{e}")
                return
            self.set_project(p, meta.get("path") or "")
            self.dirty = True
            self.update_title()
            self.flash_hint("自動保存から復元しました。忘れずに「保存」してください")
        else:
            self.clear_autosave()

    # ================================================================
    # BGM の登録
    # ================================================================
    def on_bgm_credit(self):
        if self._loading or not self.proj.bgm.path:
            return
        if self.bgm_credit.text().strip() != self.proj.bgm.credit:
            self.push_undo()
            self.proj.bgm.credit = self.bgm_credit.text().strip()
            self.dirty = True
            self.update_title()

    def register_current_bgm(self):
        from .bgmlib import BgmRegisterDialog, credit_for
        if not self.proj.bgm.path:
            return
        d = BgmRegisterDialog(self, path=self.proj.bgm.path)
        if self.proj.bgm.credit:
            d._auto = False
            d.credit.setText(self.proj.bgm.credit)
        if d.exec() == QDialog.DialogCode.Accepted:
            self.push_undo()
            self.proj.bgm.path = d.result_entry["path"]
            self.proj.bgm.credit = credit_for(self.proj.bgm.path)
            self.after_change()
            self.flash_hint("BGM を登録しました。次からは「♪ BGM」の横の「＋」で選ぶだけで使えます")

    def start_download_watch(self):
        """サイトを開いたら、ダウンロードフォルダに新しい曲が入るのを 30 分だけ見る"""
        from .bgmlib import downloads_dir
        self._dl_dir = downloads_dir()
        self._dl_since = time.time() - 5
        self._dl_seen = set()
        self._dl_until = time.time() + 30 * 60
        if not hasattr(self, "_dl_timer"):
            self._dl_timer = QTimer(self)
            self._dl_timer.setInterval(4000)
            self._dl_timer.timeout.connect(self._check_downloads)
        self._dl_timer.start()
        self.flash_hint("ダウンロードした曲を見つけたら、登録するか聞きます（30 分間）")

    def _check_downloads(self):
        if time.time() > self._dl_until:
            self._dl_timer.stop()
            return
        try:
            names = os.listdir(self._dl_dir)
        except OSError:
            return
        for n in names:
            p = os.path.join(self._dl_dir, n)
            if ext(n) not in AUDIO_EXT or p in self._dl_seen:
                continue
            try:
                if os.path.getmtime(p) < self._dl_since:
                    continue
            except OSError:
                continue
            self._dl_seen.add(p)
            self._dl_timer.stop()
            parent = QApplication.activeModalWidget() or self
            r = QMessageBox.question(parent, "BGM の登録", f"ダウンロードに新しい曲がありました：\n{n}\n\n"
                                     "BGM として登録しますか？（クレジットも一緒に記録します）",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r == QMessageBox.StandardButton.Yes:
                from .bgmlib import BgmRegisterDialog
                d = BgmRegisterDialog(parent, path=p)
                if d.exec() == QDialog.DialogCode.Accepted:
                    self.flash_hint(f"「{d.result_entry['title']}」を登録しました")
                    if isinstance(parent, QDialog) and hasattr(parent, "reload"):
                        parent.reload(d.result_entry["id"])
            self._dl_timer.start()
            break

    # ================================================================
    # 分割・削除・複製
    # ================================================================
    def split_here(self):
        self.split_at(self.engine.t)

    def split_at(self, t):
        P = self.proj
        kind, idx = self.sel
        # 声とつながっていないテロップを選んでいれば、テロップを分割
        if kind == "telop" and 0 <= idx < len(P.telops):
            tp = P.telops[idx]
            if not tp.voice_uid and tp.start + 0.1 < t < tp.end - 0.1:
                self.push_undo()
                n = copy.deepcopy(tp)
                n.uid = new_uid()
                tp.end, n.start = t, t
                P.telops.insert(idx + 1, n)
                self.select("telop", idx + 1)
                self.after_change()
                return
        i, local = self.engine.clip_at(t)
        if i is None or t >= P.video_length():
            self.flash_hint("赤い線を、切りたい映像の上に合わせてから ✂ を押してください")
            return
        c = P.clips[i]
        if local < 0.05 or local > c.length - 0.05:
            self.flash_hint("ちょうど素材の境目です。少し動かしてから ✂ を押してください")
            return
        self.push_undo()
        n = copy.deepcopy(c)
        n.uid = new_uid()
        if c.kind == "image":
            n.out_s = c.length - local
            c.out_s = local
        else:
            cut = c.in_s + local * c.speed
            c.out_s, n.in_s = cut, cut
        P.clips.insert(i + 1, n)
        self.select("clip", i + 1)
        self.after_change()
        self.flash_hint("✂ 2 つに分けました。いらない方を選んで 🗑削除（Delete キー）できます")

    def delete_selected(self):
        kind, idx = self.sel
        P = self.proj
        if self.cur() is None:
            self.flash_hint("消したいものを、下のタイムラインでクリックして選んでください")
            return
        self.push_undo()
        if kind == "clip":
            del P.clips[idx]
            nxt = min(idx, len(P.clips) - 1)
            self.select("clip" if nxt >= 0 else "", nxt)
        elif kind == "voice":
            v = P.voices.pop(idx)
            P.telops = [t for t in P.telops if t.voice_uid != v.uid]
            self.select("", -1)
        elif kind == "telop":
            del P.telops[idx]
            self.select("", -1)
        elif kind == "bgm":
            P.bgm.path = ""
            P.bgm.parts = []
            self.select("", -1)
        elif kind == "chara":
            del P.casts[idx]
            self.select("", -1)
        elif kind == "overlay":
            del P.overlays[idx]
            self.select("", -1)
        self.after_change()

    def dup_clip(self):
        kind, idx = self.sel
        if kind != "clip" or self.cur() is None:
            return
        self.push_undo()
        n = copy.deepcopy(self.proj.clips[idx])
        n.uid = new_uid()
        self.proj.clips.insert(idx + 1, n)
        self.select("clip", idx + 1)
        self.after_change()

    def dup_telop(self, idx):
        self.push_undo()
        t = self.proj.telops[idx]
        n = copy.deepcopy(t)
        n.uid, n.voice_uid = new_uid(), ""
        L = t.end - t.start
        n.start, n.end = t.end, t.end + L
        self.proj.telops.append(n)
        self.proj.telops.sort(key=lambda x: x.start)
        self.select("telop", self.proj.telops.index(n))
        self.after_change()

    def _proxy_ready(self, src):
        self.engine.refresh()
        if not self.proxy.busy():
            self.flash_hint("プレビュー用の軽いコピーができました。なめらかに動くようになります")

    def flash_hint(self, text):
        self.hint_label.setText("💡 " + text)
        self.hint_label.setStyleSheet("color:#ffd65c; padding:2px 4px;")
        QTimer.singleShot(4000, self._reset_hint)

    def _reset_hint(self):
        self.hint_label.setText(self.default_hint)
        self.hint_label.setStyleSheet("color:#9a9a9a; padding:2px 4px;")

    # ================================================================
    # 右クリック・ダブルクリック
    # ================================================================
    def on_context(self, kind, idx, t, menu):
        if kind == "edit_text":    # ダブルクリック（menu には種類が入っている）
            if menu == "telop":
                self.select("telop", idx)
                self.tp_text.setFocus()
                self.tp_text.selectAll()
            else:
                self.select("voice", idx)
                self.voice_text.setFocus()
                self.voice_text.selectAll()
            return
        if kind == "clip":
            menu.addAction("✂ ここで分割", lambda: self.split_at(t))
            menu.addAction("⧉ 複製", self.dup_clip)
            menu.addSeparator()
            menu.addAction("🗑 削除", self.delete_selected)
        elif kind == "voice":
            menu.addAction("▶ ここから再生", self.play_from_selected)
            v = self.proj.voices[idx]
            if not any(x.voice_uid == v.uid for x in self.proj.telops):
                menu.addAction("💬 テロップを作る", self.make_voice_telop)
            menu.addSeparator()
            menu.addAction("🗑 削除（テロップも）", self.delete_selected)
        elif kind == "telop":
            menu.addAction("✏ 文字を直す", lambda: (self.tp_text.setFocus(), self.tp_text.selectAll()))
            menu.addAction("⧉ 後ろに複製", lambda: self.dup_telop(idx))
            if not self.proj.telops[idx].voice_uid:
                menu.addAction("✂ ここで分割", lambda: self.split_at(t))
            menu.addSeparator()
            menu.addAction("🗑 削除", self.delete_selected)
        elif kind == "chara":
            menu.addAction("🖼 口を閉じた絵を変える", lambda: self.pick_chara_image("path"))
            menu.addAction("🖼 口を開けた絵を変える", lambda: self.pick_chara_image("path_open"))
            menu.addAction("＋ キャラを追加", self.add_cast)
            menu.addSeparator()
            menu.addAction("🗑 このキャラを外す", self.delete_selected)
        elif kind == "overlay":
            menu.addAction("▶ ここから再生", self.play_from_selected)
            menu.addSeparator()
            menu.addAction("🗑 消す", self.delete_selected)
        elif kind == "chapter":
            menu.addAction("✏ 見出しを変える", lambda: self.rename_chapter(idx))
            menu.addAction("🗑 チャプターを消す", lambda: self.delete_chapter(idx))
        elif kind == "bgm":
            menu.addAction("♪ 別の曲にする", self.choose_bgm)
            menu.addAction("🗑 BGM を外す", self.delete_selected)
        else:
            self.engine.seek(t)
            menu.addAction("💬 ここにテロップ", lambda: self.add_telop(t))
            menu.addAction("＋ 動画・画像を追加", self.add_clips)
            menu.addAction("＋ 声を追加", self.add_voices)
            menu.addAction("🔊 ここに効果音", self.add_sound)
            menu.addAction("🖼 ここに画像を重ねる", self.add_overlay_image)
            menu.addAction("🔍 ここにズーム", self.add_zoom)
            menu.addAction("🔖 ここにチャプター", self.add_chapter)
            menu.addAction("🧍 キャラを追加", self.add_cast)
            menu.addAction("♪ BGM を選ぶ", self.choose_bgm)

    # ================================================================
    # 右側での編集
    # ================================================================
    def on_clip_edit(self):
        if self._loading:
            return
        c = self.cur()
        if not isinstance(c, Clip):
            return
        self.push_undo(("clip", c.uid))
        if c.kind == "image":
            c.in_s, c.out_s = 0.0, self.clip_img_len.value()
        else:
            c.in_s = min(self.clip_in.value(), c.src_duration - 0.1)
            c.out_s = min(c.src_duration, max(self.clip_out.value(), c.in_s + 0.1))
            c.volume = self.clip_vol.value() / 100
            c.speed = round(self.clip_speed.value(), 3)
        self.after_change()

    # ---- 読み方の辞書・声の作り直し ----
    def open_yomi(self):
        from .yomi import YomiDialog
        v = self.cur()
        c = self.proj.cast_of_voice(v) if isinstance(v, Voice) else None
        YomiDialog(self, c.style_id if c is not None else None).exec()

    def _style_of_voice(self, v):
        c = self.proj.cast_of_voice(v)
        if c is not None and c.style_id >= 0:
            return c.style_id
        return None

    def _remake(self, v, idx):
        from .busy import call
        from .voicevox import safe_name, synthesize, wav_length
        sid = self._style_of_voice(v)
        if sid is None:
            return "話す人の VOICEVOX の声が分かりません（「台本から声」で作った声だけ作り直せます）"
        speed = float(self.settings.value("script/speed", 1.1))
        wav = call(synthesize, v.text, sid, speed)
        d = self.voice_dir()
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"{time.strftime('%H%M%S')}_{idx:03d}_re_{safe_name(v.cast or 'voice', 10)}_"
                               f"{safe_name(v.text)}.wav")
        with open(path, "wb") as f:
            f.write(wav)
        with open(os.path.splitext(path)[0] + ".txt", "w", encoding="utf-8") as f:
            f.write(v.text)
        v.path = path
        v.length = wav_length(path) or v.length
        return ""

    def remake_voice(self):
        v = self.cur()
        if not isinstance(v, Voice):
            return
        if not v.text.strip():
            QMessageBox.information(self, APP_NAME, "セリフが空なので作り直せません。")
            return
        self.push_undo()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            err = self._remake(v, 1)
        except Exception as e:  # noqa: BLE001
            err = f"VOICEVOX につながりませんでした。起動しているか確かめてください。\n{e}"
        finally:
            QApplication.restoreOverrideCursor()
        if err:
            QMessageBox.warning(self, APP_NAME, err)
            return
        self._after_remake()
        self.flash_hint("声を作り直しました")

    def remake_all_voices(self):
        vs = [v for v in self.proj.voices if v.text.strip() and self._style_of_voice(v) is not None]
        if not vs:
            QMessageBox.information(self, APP_NAME, "作り直せる声がありません（「台本から声」で作った声だけ作り直せます）。")
            return
        if QMessageBox.question(self, APP_NAME, f"{len(vs)} 個の声を、今のセリフと読み方の辞書で作り直します。"
                                "よろしいですか？") != QMessageBox.StandardButton.Yes:
            return
        from PySide6.QtWidgets import QProgressDialog
        self.push_undo()
        prog = QProgressDialog("声を作り直しています…", "やめる", 0, len(vs), self)
        prog.setWindowTitle(APP_NAME)
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        err = ""
        for n, v in enumerate(vs):
            if prog.wasCanceled():
                break
            prog.setValue(n)
            prog.setLabelText(f"{n + 1} / {len(vs)}：{v.text[:24]}")
            QApplication.processEvents()
            try:
                err = self._remake(v, n + 1)
            except Exception as e:  # noqa: BLE001
                err = f"VOICEVOX につながりませんでした。起動しているか確かめてください。\n{e}"
            if err:
                break
        prog.close()
        self._after_remake()
        if err:
            QMessageBox.warning(self, APP_NAME, err)
        else:
            self.flash_hint("声を作り直しました")

    def _after_remake(self):
        self.proj.sync_linked_telops()
        vs = sorted(self.proj.voices, key=lambda x: x.start)
        over = any(a.end > b.start + 0.05 for a, b in zip(vs, vs[1:]))
        self.after_change()
        self.fill_panel()
        if over:
            QMessageBox.information(self, APP_NAME, "声の長さが変わって、次の声と重なっている所があります。\n"
                                    "「全部の声」の「そろえて並べ直す」を押すと、すき間をそろえて並べ直せます。")

    def on_voice_edit(self):
        if self._loading:
            return
        v = self.cur()
        if not isinstance(v, Voice):
            return
        self.push_undo(("voice", v.uid))
        old = v.text
        v.text = self.voice_text.text()
        v.start = self.voice_start.value()
        v.volume = self.voice_vol.value() / 100
        for t in self.proj.telops:
            if t.voice_uid == v.uid and t.text == old:
                t.text = v.text
        self.proj.sync_linked_telops()
        self.proj.telops.sort(key=lambda t: t.start)
        self.after_change()

    def on_telop_edit(self):
        if self._loading:
            return
        t = self.cur()
        if not isinstance(t, Telop):
            return
        self.push_undo(("telop", t.uid))
        t.text = self.tp_text.toPlainText()
        if not t.voice_uid:
            t.start = self.tp_start.value()
            t.end = max(self.tp_end.value(), t.start + 0.1)
        pos = ["bottom", "top", "center"][self.tp_pos.currentIndex()]
        if pos != t.position:
            t.dx = t.dy = 0.0     # 場所を選び直したら、ドラッグでずらした分は戻す
        t.position = pos
        al = ["center", "left", "right"][self.tp_align.currentIndex()]
        if al != t.align:
            t.dx = 0.0
        t.align = al
        t.size = self.tp_size.value()
        t.box = self.tp_box.isChecked()
        self.proj.telops.sort(key=lambda x: x.start)   # 並び替えで番号が変わっても選択を保つ
        self.sel = ("telop", self.proj.telops.index(t))
        self.timeline.set_selection(*self.sel)
        self._loading = True      # 入力中にカーソルが飛ばないよう、右側は書き直さない
        try:
            self.after_change()
        finally:
            self._loading = False

    def on_bgm_edit(self):
        if self._loading:
            return
        b = self.proj.bgm
        self.push_undo(("bgm",))
        b.volume = self.bgm_vol.value() / 100
        b.fade_out = self.bgm_fade.value()
        b.duck = self.bgm_duck.isChecked()
        self.after_change()

    def pick_color(self, which):
        t = self.cur()
        if not isinstance(t, Telop):
            return
        c = QColorDialog.getColor(QColor(getattr(t, which)), self, "色を選ぶ")
        if c.isValid():
            self.push_undo()
            setattr(t, which, c.name())
            self.after_change()

    def unlink_telop(self):
        t = self.cur()
        if isinstance(t, Telop):
            self.push_undo()
            t.voice_uid = ""
            self.after_change()

    # ---- プレビューで直接動かす ----
    def _kind_of(self, obj):
        if isinstance(obj, Cast) and obj in self.proj.casts:
            return "chara", self.proj.casts.index(obj)
        if isinstance(obj, Telop) and obj in self.proj.telops:
            return "telop", self.proj.telops.index(obj)
        if isinstance(obj, Overlay) and obj in self.proj.overlays:
            return "overlay", self.proj.overlays.index(obj)
        return None, -1

    def on_preview_pressed(self, obj):
        kind, idx = self._kind_of(obj)
        if kind:
            self.select(kind, idx)

    def on_preview_moved(self, obj, dx_px, dy_px):
        kind, idx = self._kind_of(obj)
        if not kind:
            return
        W, H = self.proj.width, self.proj.height
        fx, fy = dx_px / W, dy_px / H
        self.push_undo()
        if kind == "chara":
            obj.dx = round(max(-0.9, min(0.9, obj.dx + fx)), 3)
            obj.dy = round(max(-0.6, min(0.8, obj.dy + fy)), 3)
        elif kind == "overlay":
            obj.x = round(max(0.0, min(1.0, obj.x + fx)), 3)
            obj.y = round(max(0.0, min(1.0, obj.y + fy)), 3)
        else:
            shift = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
            group = [obj]
            if obj.voice_uid and not shift:
                # セリフのテロップは、同じ場所にあるものをまとめて動かす
                group = [t for t in self.proj.telops if t.voice_uid and t.position == obj.position
                         and abs(t.dx - obj.dx) < 1e-6 and abs(t.dy - obj.dy) < 1e-6]
            for t in group:
                t.dx = round(max(-0.9, min(0.9, t.dx + fx)), 3)
                t.dy = round(max(-0.9, min(0.9, t.dy + fy)), 3)
            if len(group) > 1:
                self.flash_hint(f"セリフのテロップ {len(group)} 個をまとめて動かしました")
        self.after_change()
        kind, idx = self._kind_of(obj)
        self.select(kind, idx)

    def reset_telop_shift(self):
        t = self.cur()
        if not isinstance(t, Telop):
            return
        self.push_undo()
        group = [x for x in self.proj.telops if x.voice_uid and x.position == t.position] if t.voice_uid else [t]
        for x in group:
            x.dx = x.dy = 0.0
        self.after_change()

    def apply_style_all(self):
        t = self.cur()
        if not isinstance(t, Telop):
            return
        self.push_undo()
        for o in self.proj.telops:
            o.position, o.size, o.color, o.outline, o.box = t.position, t.size, t.color, t.outline, t.box
            o.dx, o.dy = t.dx, t.dy
        self.after_change()
        self.flash_hint(f"{len(self.proj.telops)} 個のテロップを同じ見た目にしました")

    def rearrange_voices(self):
        if not self.proj.voices:
            return
        self.push_undo()
        gap = self.voice_gap.value()
        self.proj.voices.sort(key=lambda v: v.start)
        t = self.proj.voices[0].start
        for v in self.proj.voices:
            v.start = round(t, 2)
            t = v.end + gap
        self.proj.sync_linked_telops()
        self.proj.telops.sort(key=lambda x: x.start)
        self.after_change()

    # ================================================================
    # サムネイル
    # ================================================================
    def open_thumbnail(self):
        from .thumbnail import ThumbnailDialog
        self.engine.pause()
        ThumbnailDialog(self).exec()

    # ================================================================
    # 書き出し
    # ================================================================
    def export(self, proj=None, name=None):
        if not isinstance(proj, Project):     # ボタンから呼ばれたとき（True/False が来る）
            proj = None
        if not isinstance(name, str):
            name = None
        if not tools_ok():
            QMessageBox.warning(self, APP_NAME, "ffmpeg が見つかりません。\nsudo apt install ffmpeg で入れてください。")
            return
        P = proj if proj is not None else self.proj
        if not (P.clips or P.voices or P.telops):
            QMessageBox.information(self, APP_NAME, "まだ何も入っていません。\n右の「はじめかた」の ① から始めてください。")
            return
        missing = [p for p in [c.path for c in P.clips] + [v.path for v in P.voices]
                   + ([P.bgm.path] if P.bgm.path else [])
                   + [x.get("path") for x in (P.bgm.parts or []) if x.get("path")] if not os.path.exists(p)]
        if missing:
            QMessageBox.warning(self, APP_NAME, "見つからないファイルがあります：\n" + "\n".join(missing[:10]))
            return
        self.engine.pause()
        o = self._outro() if proj is None else None
        if o and self.proj.clips and not self._is_outro(self.proj.clips[-1], o) \
                and self.settings.value("outro/ask", True, type=bool):
            box = QMessageBox(self)
            box.setWindowTitle(APP_NAME)
            box.setText(f"最後に入れる映像（{os.path.basename(o['path'])}）がまだ付いていません。付けますか？")
            b_add = box.addButton("付けて書き出す", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("付けずに書き出す", QMessageBox.ButtonRole.NoRole)
            b_cancel = box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is b_cancel:
                return
            if box.clickedButton() is b_add:
                self.add_outro(quiet=True)
        if proj is None and self.settings.value("export/check", True, type=bool):
            if not self.review_check(manual=False):
                return
        base = name or (os.path.splitext(os.path.basename(self.path))[0] if self.path else "動画")
        vids = os.path.expanduser("~/ビデオ")
        start_dir = self.settings.value("dir/export", vids if os.path.isdir(vids) else os.path.expanduser("~"))
        inputs = {os.path.realpath(x) for x in [c.path for c in P.clips] + [v.path for v in P.voices]
                  + ([P.bgm.path] if P.bgm.path else [])}
        suggest = os.path.join(start_dir, base + ".mp4")
        n = 1
        while os.path.realpath(suggest) in inputs:   # 素材と同じ名前は避ける
            suggest = os.path.join(start_dir, f"{base}_完成{'' if n == 1 else n}.mp4")
            n += 1
        while True:
            out, _ = QFileDialog.getSaveFileName(self, "動画の保存先", suggest, "MP4 動画 (*.mp4)")
            if not out:
                return
            if not out.lower().endswith(".mp4"):
                out += ".mp4"
            if os.path.realpath(out) not in inputs:
                break
            QMessageBox.warning(self, APP_NAME,
                                "そのファイルは素材として使っているので、上書きできません。\n"
                                "別の名前（例：○○_完成.mp4）にしてください。")
            suggest = os.path.splitext(out)[0] + "_完成.mp4"
        self.settings.setValue("dir/export", os.path.dirname(out))
        work = tempfile.mkdtemp(dir=self.workdir)
        gpu = None
        if self.settings.value("export/gpu", True, type=bool):
            from .gpu import detect
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                gpu = detect()
            finally:
                QApplication.restoreOverrideCursor()
        self._run_export(P, out, work, gpu)

    def review_check(self, manual=False):
        """書き出す前のおさらい。書き出してよければ True"""
        from .check import ReviewDialog, find_issues
        issues = find_issues(self.proj)
        if not issues:
            if manual:
                QMessageBox.information(self, APP_NAME, "✅ 気になる所は見つかりませんでした。")
            return True
        d = ReviewDialog(self, issues, exporting=not manual)
        d.jump.connect(self._jump_to_issue)
        return d.exec() == QDialog.DialogCode.Accepted

    def _jump_to_issue(self, kind, idx, t):
        if kind and idx >= 0:
            self.select(kind, idx)
        if t is not None:
            self.engine.seek(float(t) + 0.01)

    def _set_gpu(self, on):
        self.settings.setValue("export/gpu", bool(on))

    def test_gpu(self):
        from .gpu import detect, forget
        forget()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            g = detect()
        finally:
            QApplication.restoreOverrideCursor()
        if g:
            self.act_gpu.setChecked(True)
            QMessageBox.information(self, APP_NAME, f"✅ {g['label']}が使えます（{g['kind']} {g['device']}）。\n"
                                    "書き出しが速くなります。")
        else:
            self.act_gpu.setChecked(False)
            QMessageBox.information(self, APP_NAME, "このパソコンでは、グラフィック機能での書き出しは使えませんでした。\n"
                                    "今までどおり CPU で書き出します（画質は同じです）。")

    def _run_export(self, P, out, work, gpu):
        try:
            cmd, total = build_command(P, out, work, gpu=gpu)
        except Exception as e:
            QMessageBox.critical(self, APP_NAME, f"準備でエラーが起きました：\n{e}")
            return
        how = f"（{gpu['label']}で速く書き出しています）" if gpu else ""
        dlg = QProgressDialog(f"動画を書き出しています…\n{how}".rstrip(), "中止", 0, 1000, self)
        dlg.setWindowTitle(APP_NAME)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        proc = QProcess(self)
        self.proc = proc
        log: list[str] = []
        t0 = time.monotonic()

        def on_out():
            for line in bytes(proc.readAllStandardOutput()).decode(errors="ignore").splitlines():
                if line.startswith(("out_time_us=", "out_time_ms=")):
                    try:
                        dlg.setValue(min(999, int(int(line.split("=", 1)[1]) / 1e6 / total * 1000)))
                    except ValueError:
                        pass

        def on_err():
            log.append(bytes(proc.readAllStandardError()).decode(errors="ignore"))
            del log[:-50]

        def on_done(code, status):
            self.proc = None
            canceled = dlg.wasCanceled()
            dlg.reset()
            if canceled:
                return
            if code != 0 and gpu:
                # グラフィック機能でうまくいかなければ、ふつうの方法でやり直す（次からも使わない）
                self.act_gpu.setChecked(False)
                self.flash_hint("グラフィック機能での書き出しがうまくいかなかったので、ふつうの方法でやり直します")
                self._run_export(P, out, work, None)
                return
            if code != 0:
                QMessageBox.critical(self, APP_NAME, "書き出しに失敗しました。\n\n" + "".join(log)[-1500:])
                return
            took = int(time.monotonic() - t0)
            box = QMessageBox(self)
            box.setWindowTitle(APP_NAME)
            box.setText(f"動画ができました！（{took // 60}分{took % 60:02d}秒かかりました）\n{out}")
            if P is self.proj:
                self.proj.post["video_file"] = out
                self.dirty = True
            desc_btn = None
            if P.post.get("kiki_desc"):
                box.setText(box.text() + "\n\n勉強用の動画です。YouTube では「非公開」か「限定公開」にしてアップロードしてください。")
                desc_btn = box.addButton("📝 概要欄を確かめる", QMessageBox.ButtonRole.ActionRole)
            pack_btn = box.addButton("📦 投稿パックを作る", QMessageBox.ButtonRole.ActionRole)
            open_btn = box.addButton("フォルダを開く", QMessageBox.ButtonRole.ActionRole)
            play_btn = box.addButton("再生する", QMessageBox.ButtonRole.ActionRole)
            box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if desc_btn is not None and box.clickedButton() == desc_btn:
                self.open_post()
            elif box.clickedButton() == pack_btn:
                self.make_post_pack(out)
            elif box.clickedButton() == open_btn:
                subprocess.Popen(["xdg-open", os.path.dirname(out)])
            elif box.clickedButton() == play_btn:
                subprocess.Popen(["xdg-open", out])

        proc.readyReadStandardOutput.connect(on_out)
        proc.readyReadStandardError.connect(on_err)
        proc.finished.connect(on_done)
        dlg.canceled.connect(proc.kill)
        proc.start(cmd[0], cmd[1:])

    # ================================================================
    # ファイル
    # ================================================================
    def maybe_save(self):
        if not self.dirty:
            return True
        r = QMessageBox.question(self, APP_NAME, "変更が保存されていません。保存しますか？",
                                 QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                 | QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Save:
            return self.save()
        if r == QMessageBox.StandardButton.Discard:
            self.clear_autosave()
            return True
        return False

    def new_project(self):
        if self.maybe_save():
            self.set_project(Project())
            if self._template_on():
                self.apply_template(quiet=True)
                self.dirty = False
                self.update_title()

    def open_project(self, path=None):
        if isinstance(path, bool):
            path = None
        if not self.maybe_save():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "プロジェクトを開く", self._last_dir("project"), PROJECT_FILTER)
        if not path:
            return
        try:
            p = Project.load(path)
        except Exception as e:
            QMessageBox.critical(self, APP_NAME, f"開けませんでした：\n{e}")
            return
        self._remember_dir("project", path)
        self.set_project(p, path)

    def save(self):
        if not self.path:
            path, _ = QFileDialog.getSaveFileName(self, "保存",
                                                  os.path.join(self._last_dir("project"), "無題.kirihari"),
                                                  PROJECT_FILTER)
            if not path:
                return False
            if not path.endswith(".kirihari"):
                path += ".kirihari"
            self._remember_dir("project", path)
            self.path = path
        try:
            self.proj.save(self.path)
        except OSError as e:
            QMessageBox.critical(self, APP_NAME, f"保存できませんでした：\n{e}")
            return False
        self.dirty = False
        self.update_title()
        self.clear_autosave()
        self.flash_hint("保存しました")
        return True

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add_files([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])

    def closeEvent(self, e):
        if not self.maybe_save():
            e.ignore()
            return
        if self.proc:
            self.proc.kill()
        self.engine.pause()
        self.cache.stop_all()
        self.proxy.stop_all()
        self.clear_autosave()
        shutil.rmtree(self.workdir, ignore_errors=True)
        e.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("kirihari-mado")
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName("kirihari-mado")
    icon_path = "/usr/share/icons/hicolor/scalable/apps/kirihari-mado.svg"
    if not os.path.exists(icon_path):
        icon_path = os.path.join(os.path.dirname(__file__), "..", "kirihari-mado.svg")
    app.setWindowIcon(QIcon(icon_path))
    w = MainWindow()
    w.show()
    args = [a for a in sys.argv[1:] if os.path.exists(a)]
    if args:
        QTimer.singleShot(200, lambda: w.add_files(args))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
