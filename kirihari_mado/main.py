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

from PySide6.QtCore import Qt, QSettings, QProcess, QTimer, QSize
from PySide6.QtGui import QAction, QColor, QKeySequence, QShortcut, QIcon, QFont, QImage, QPixmap, QPainter
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QDialog, QDialogButtonBox, QInputDialog, QMenu, QColorDialog, QComboBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton, QScrollArea,
    QSizePolicy, QSlider, QSpinBox, QSplitter, QStackedWidget, QToolBar, QVBoxLayout,
    QWidget,
)

from . import APP_NAME, __version__
from .media import (AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, VOICE_EXT, ext, fmt_time,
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
    b.clicked.connect(slot)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if tip:
        b.setToolTip(tip)
    return b


def small_button(text, slot, tip=""):
    b = QPushButton(text)
    b.clicked.connect(slot)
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
        self.cache = MediaCache(self.workdir, self)
        self.engine = Engine(self.view, self, cache=self.cache)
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

        tools = QHBoxLayout()
        tools.addWidget(small_button("＋ 動画・画像", self.add_clips, "背景・録画・画像を入れる"))
        tools.addWidget(small_button("📜 台本から声", self.open_script, "台本を書くと VOICEVOX で声を作って並べる"))
        tools.addWidget(small_button("＋ 声", self.add_voices, "VOICEVOX で書き出した .wav を入れる"))
        self.auto_telop = QCheckBox("テロップも自動で")
        self.auto_telop.setChecked(True)
        self.auto_telop.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        tools.addWidget(self.auto_telop)
        tools.addWidget(small_button("＋ テロップ", self.add_telop, "再生位置にテロップを入れる"))
        self.ov_btn = small_button("✨ 重ね ▾", lambda: None, "効果音・画像・ズームを入れる")
        ov_menu = QMenu(self)
        ov_menu.addAction("🔊 効果音を入れる", self.add_sound)
        ov_menu.addAction("🖼 画像を重ねる", self.add_overlay_image)
        ov_menu.addAction("🔍 ズームを入れる", self.add_zoom)
        self.ov_btn.setMenu(ov_menu)
        tools.addWidget(self.ov_btn)
        tools.addWidget(small_button("🧍 キャラ", self.add_cast, "話す人（立ち絵・テロップの色）を追加"))
        tools.addWidget(small_button("♪ BGM", self.choose_bgm))
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        tools.addWidget(sep)
        self.split_btn = small_button("✂ 分割 (S)", self.split_here, "赤い線の所で 2 つに切る")
        self.del_btn = small_button("🗑 削除 (Del)", self.delete_selected, "選んでいるものを消す")
        tools.addWidget(self.split_btn)
        tools.addWidget(self.del_btn)
        tools.addWidget(small_button("🔇 無音カット", self.silence_cut,
                                     "選んだ動画の、音がない所・画面が止まっている所を自動で切る"))
        tools.addWidget(small_button("🔖 チャプター", self.add_chapter, "赤い線の所にチャプター（目次）を入れる"))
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
        if not tools_ok():
            QTimer.singleShot(300, lambda: QMessageBox.warning(
                self, APP_NAME, "ffmpeg が見つかりません。\n端末で次を実行してください：\n\nsudo apt install ffmpeg"))

    # ================================================================
    # 画面づくり
    # ================================================================
    def _build_toolbar(self):
        tb = QToolBar("メイン")
        tb.setMovable(False)
        self.addToolBar(tb)

        def act(text, slot, tip=""):
            a = QAction(text, self)
            a.triggered.connect(slot)
            a.setToolTip(tip or text)
            tb.addAction(a)
            return a

        act("新規", self.new_project)
        act("開く", self.open_project)
        act("保存", self.save, "保存（Ctrl+S）")
        tb.addSeparator()
        self.undo_act = act("↶ 元に戻す", self.undo, "元に戻す（Ctrl+Z）")
        self.redo_act = act("↷ やり直す", self.redo, "やり直す（Ctrl+Shift+Z）")
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)
        tb.addWidget(QLabel("動画の形 "))
        self.res_combo = QComboBox()
        self.res_combo.addItems(list(RESOLUTIONS.keys()))
        self.res_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.res_combo.currentTextChanged.connect(self.on_resolution)
        tb.addWidget(self.res_combo)
        tb.addWidget(QLabel("  "))
        po = QPushButton("📝 投稿の準備")
        po.setStyleSheet("QPushButton{padding:6px 12px;}")
        po.setToolTip("チャプター・概要欄・字幕ファイルを作る")
        po.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        po.clicked.connect(self.open_post)
        tb.addWidget(po)
        tb.addWidget(QLabel(" "))
        th = QPushButton("🖼 サムネイル")
        th.setStyleSheet("QPushButton{padding:6px 12px;}")
        th.setToolTip("YouTube 用のサムネイル画像（1280×720）を作る")
        th.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        th.clicked.connect(self.open_thumbnail)
        tb.addWidget(th)
        tb.addWidget(QLabel(" "))
        ex = QPushButton("💾 動画を書き出す")
        ex.setStyleSheet("QPushButton{background:#2b7de9; color:white; font-weight:bold; padding:6px 16px;"
                         " border-radius:4px;} QPushButton:hover{background:#3d8df5;}")
        ex.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        ex.clicked.connect(self.export)
        tb.addWidget(ex)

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

    def _typing(self):
        w = QApplication.focusWidget()
        return isinstance(w, (QLineEdit, QPlainTextEdit, QAbstractSpinBox))

    # ---- 右側のページ ----
    def _page_start(self):
        w = QWidget()
        l = QVBoxLayout(w)
        l.addWidget(title_label("はじめかた"))
        l.addWidget(note_label("上から順番にやれば、ずんだもん動画ができます。"))
        l.addSpacing(6)
        l.addWidget(big_button("① 動画・画像を入れる", self.add_clips, "背景にする画像、画面録画、撮った動画など"))
        l.addWidget(note_label("背景・立ち絵・画面録画など。下の「🎬 映像」に並びます。"))
        l.addWidget(big_button("② 台本から声を作る（VOICEVOX）", self.open_script))
        l.addWidget(note_label("「ずんだもん：こんにちは」のように台本を書くと、声・テロップ・チャプターが自動でできます。"
                               "書き出した .wav を「＋ 声」で入れることもできます。"))
        l.addWidget(big_button("③ キャラの立ち絵を入れる（口パク）", self.add_cast))
        l.addWidget(note_label("話す人ごとに立ち絵とテロップの色を決められます。声に合わせて口が動きます。"))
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
        self.clip_form = f
        l.addLayout(f)
        l.addWidget(note_label("タイムラインで素材の両端をつまんでも長さを変えられます。"))
        l.addWidget(big_button("✂ 赤い線の所で分割", self.split_here))
        self.clip_silence_btn = big_button("🔇 無音・止まった所を自動カット", self.silence_cut)
        l.addWidget(self.clip_silence_btn)
        l.addWidget(big_button("⧉ 複製する", self.dup_clip))
        l.addWidget(big_button("🗑 この素材を消す", self.delete_selected))
        l.addStretch()
        self.clip_in.valueChanged.connect(self.on_clip_edit)
        self.clip_out.valueChanged.connect(self.on_clip_edit)
        self.clip_img_len.valueChanged.connect(self.on_clip_edit)
        self.clip_vol.valueChanged.connect(self.on_clip_edit)
        return w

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
        f.addRow("セリフ", self.voice_text)
        f.addRow("話す人", self.voice_cast)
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
        l.addWidget(big_button("🗑 この声を消す（テロップも）", self.delete_selected))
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
        f.addRow("大きさ", self.tp_size)
        cr = QHBoxLayout()
        cr.addWidget(self.tp_color)
        cr.addWidget(QLabel("ふち"))
        cr.addWidget(self.tp_outline)
        f.addRow("文字の色", cr)
        f.addRow("", self.tp_box)
        l.addLayout(f)
        l.addWidget(big_button("🎨 この見た目を全部のテロップに", self.apply_style_all))
        l.addWidget(big_button("🗑 このテロップを消す", self.delete_selected))
        l.addStretch()
        self.tp_text.textChanged.connect(self.on_telop_edit)
        self.tp_start.valueChanged.connect(self.on_telop_edit)
        self.tp_end.valueChanged.connect(self.on_telop_edit)
        self.tp_pos.currentIndexChanged.connect(self.on_telop_edit)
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
        f.addRow("音量", vr)
        f.addRow("最後のフェードアウト", self.bgm_fade)
        f.addRow("", self.bgm_duck)
        l.addLayout(f)
        l.addWidget(note_label("動画の長さに合わせて自動でくり返し、最後は小さくなって終わります。\n"
                               "※ YouTube では、使ってよい音源（著作権フリーなど）を選んでください。"))
        l.addWidget(big_button("♪ 別の曲にする", self.choose_bgm))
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
        f.addRow("場所", self.ch_pos)
        f.addRow("大きさ", sr)
        f.addRow("", self.ch_flip)
        f.addRow("口パクの感度", se)
        l.addLayout(f)
        l.addWidget(note_label(
            "このキャラの声（台本で「名前：」を付けた行）のときだけ口が動き、テロップもこの色になります。\n"
            "生成 AI の絵は「白い背景」などの単色で作ると、🪄で背景をきれいに消せます。"))
        l.addWidget(big_button("🪄 背景を透明にする", self.chara_transparent))
        l.addWidget(big_button("🎨 テロップの色をこのキャラの声に反映", self.apply_cast_colors))
        l.addWidget(big_button("▶ このキャラの声から再生", self.play_first_voice))
        l.addWidget(big_button("＋ キャラを追加", self.add_cast))
        l.addWidget(big_button("🗑 このキャラを外す", self.delete_selected))
        l.addStretch()
        self.cs_name.editingFinished.connect(self.on_cast_name)
        self.ch_pos.currentIndexChanged.connect(self.on_chara_edit)
        self.ch_size.valueChanged.connect(self.on_chara_edit)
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
                self.clip_out.setMaximum(c.src_duration if not img else 36000)
                self.clip_in.setValue(c.in_s)
                self.clip_out.setValue(c.out_s)
                self.clip_img_len.setValue(c.length)
                self.clip_len.setText(fmt_time(c.length) + ("" if img else f"（元の長さ {fmt_time(c.src_duration)}）"))
                self.clip_vol.setEnabled(c.has_audio)
                self.clip_vol.setValue(int(round(min(1.0, c.volume) * 100)))
                self.clip_vol_label.setText(f"{self.clip_vol.value()}%" if c.has_audio else "音なし")
                self.clip_silence_btn.setVisible(not img)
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
                self.ch_close.setText(os.path.basename(ch.path) if ch.path else "（なし）")
                self.ch_open.setText(os.path.basename(ch.path_open) if ch.path_open else "（なし）")
                self.ch_pos.setCurrentIndex({"right": 0, "left": 1, "center": 2}.get(ch.position, 0))
                self.ch_size.setValue(int(round(ch.size * 100)))
                self.ch_size_label.setText(f"{self.ch_size.value()}%")
                self.ch_flip.setChecked(ch.flip)
                self.ch_sens.setValue(ch.sens)
                self.ch_sens_label.setText(str(ch.sens))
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
                    "sound": "効果音は「✨ 重ね ▾」→「効果音を入れる」で、入っている音か自分のファイルから選べます。",
                    "zoom": "画面録画の一部を大きく見せます。位置のスライダーで、大きくしたい場所に合わせてください。"
                            "始めと終わりはなめらかに動きます。"}[o.kind])
            elif kind == "bgm":
                b = obj
                self.bgm_name.setText(os.path.basename(b.path))
                self.bgm_vol.setValue(int(round(b.volume * 100)))
                self.bgm_vol_label.setText(f"{self.bgm_vol.value()}%")
                self.bgm_fade.setValue(b.fade_out)
                self.bgm_duck.setChecked(b.duck)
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
        projects = [f for f in files if f.endswith(".kirihari")]
        if projects:
            self.open_project(projects[0])
            return
        if row == "chara":            # 立ち絵の行に画像を落とした
            imgs = [f for f in files if ext(f) in IMAGE_EXT]
            if imgs:
                self.add_cast(imgs[0], imgs[1] if len(imgs) > 1 else None)
                files = [f for f in files if f not in imgs]
        clips = [f for f in files if ext(f) in VIDEO_EXT | IMAGE_EXT]
        voices = [f for f in files if ext(f) in VOICE_EXT]
        music = [f for f in files if ext(f) in AUDIO_EXT - VOICE_EXT]
        if row == "bgm" and voices and not music:      # BGM の行に wav を落とした
            music, voices = voices, []
        if clips:
            self.add_clips(clips, at_time=t if row == "clip" else None)
        if voices:
            self.add_voices(voices, at_time=t if row in ("voice", "telop") else None)
        if music:
            self.choose_bgm(music[0])

    def add_clips(self, files=None, at_time=None):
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
        tmpl = self.proj.telops[-1] if self.proj.telops else Telop(box=False, size=60)
        return dict(position=tmpl.position, size=tmpl.size, color=tmpl.color, outline=tmpl.outline, box=tmpl.box)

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

    def add_telop(self, at=None):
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
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "BGM を選ぶ", self._last_dir("bgm"), AUDIO_FILTER)
        if not path:
            return
        self._remember_dir("bgm", path)
        self.push_undo()
        self.proj.bgm.path = path
        self.select("bgm", 0)
        self.after_change()

    # ================================================================
    # 立ち絵
    # ================================================================
    def add_cast(self, path=None, path_open=None, name=None):
        """キャラ（話す人）を追加。立ち絵の絵も選ぶ"""
        if path is None:
            if name is None:
                default = "ずんだもん" if not self.proj.casts else ("めたん" if len(self.proj.casts) == 1 else
                                                                     f"キャラ{len(self.proj.casts) + 1}")
                name, ok = QInputDialog.getText(self, "キャラを追加", "名前（台本の「名前：」と同じにします）", text=default)
                if not ok or not name.strip():
                    return
                name = name.strip()
            path, _ = QFileDialog.getOpenFileName(self, f"{name} の立ち絵：口を閉じた絵（なければキャンセル）",
                                                  self._last_dir("chara"), IMAGE_FILTER)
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

    def _new_cast(self, name, style_id=-1, style_label=""):
        n = len(self.proj.casts)
        col, out = CAST_COLORS[n % len(CAST_COLORS)]
        c = Cast(name=name, style_id=style_id, style_label=style_label, color=col, outline=out,
                 position=CAST_POSITIONS[n % 2])
        self.proj.casts.append(c)
        return c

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

    def make_transparent(self, path, path_open=None, ask=True):
        """背景が透明でなければ、透明にした PNG を作る。戻り値 (path, path_open)、やめたら None"""
        img = QImage(path)
        if img.isNull():
            QMessageBox.warning(self, APP_NAME, "画像を読み込めませんでした。")
            return None
        if ask:
            if has_transparent_edge(img):
                return path, path_open
            r = QMessageBox.question(
                self, APP_NAME, "この絵は背景が透明ではありません。\n背景を自動で消して、立ち絵にしますか？\n"
                "（生成 AI で白い背景などで作った絵に向いています）",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return path, path_open
        dlg = BgRemoveDialog(self, path)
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
        path, _ = QFileDialog.getOpenFileName(self, "画像を選ぶ", self._last_dir("chara"), IMAGE_FILTER)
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
        self.after_change()

    def on_chara_edit(self):
        ch = self.cur()
        if self._loading or not isinstance(ch, Cast):
            return
        self.push_undo(("chara", ch.uid))
        ch.position = ["right", "left", "center"][self.ch_pos.currentIndex()]
        ch.size = self.ch_size.value() / 100
        ch.flip = self.ch_flip.isChecked()
        ch.sens = self.ch_sens.value()
        self.after_change()

    def play_first_voice(self):
        c = self.cur()
        vs = [v for v in self.proj.voices if not isinstance(c, Cast) or self.proj.cast_of_voice(v) is c]
        if vs:
            v = min(vs, key=lambda x: x.start)
            self.engine.seek(v.start)
            self.engine.play()
        else:
            self.flash_hint("このキャラの声がまだありません。「📜 台本から声」で作ると口パクを確認できます")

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

    def apply_script(self, r):
        P = self.proj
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
        msg = f"{count} 個の声を作って並べました。"
        if r.get("error"):
            msg += f"\n（途中で止まりました：{r['error']}）"
        if any(not c.path for c in P.casts):
            msg += "\n\n立ち絵がまだのキャラは、下の「🧍 キャラ」の行をクリックして絵を選べます。"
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
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-f", "lavfi",
                                "-i", f"aevalsrc={expr}:s=44100:d={lens[name]}", "-af", "afade=t=out:st="
                                f"{lens[name] - 0.05:.2f}:d=0.05", path], capture_output=True)
            if os.path.exists(path):
                out[name] = path
        return out

    def add_sound(self):
        sounds = self.builtin_sounds()
        menu = QMenu(self)
        for name, path in sounds.items():
            menu.addAction(f"🔊 {name}", lambda p=path: self._add_sound_file(p))
        menu.addSeparator()
        menu.addAction("📁 自分のファイルから選ぶ…", self._add_sound_pick)
        menu.exec(self.ov_btn.mapToGlobal(self.ov_btn.rect().bottomLeft()))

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
        args = detect_args(c.path, c.in_s, c.length, mode, noise, min_dur)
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
            cut = c.in_s + local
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
        self.after_change()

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
        t.position = ["bottom", "top", "center"][self.tp_pos.currentIndex()]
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

    def apply_style_all(self):
        t = self.cur()
        if not isinstance(t, Telop):
            return
        self.push_undo()
        for o in self.proj.telops:
            o.position, o.size, o.color, o.outline, o.box = t.position, t.size, t.color, t.outline, t.box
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
    def export(self):
        if not tools_ok():
            QMessageBox.warning(self, APP_NAME, "ffmpeg が見つかりません。\nsudo apt install ffmpeg で入れてください。")
            return
        P = self.proj
        if not (P.clips or P.voices or P.telops):
            QMessageBox.information(self, APP_NAME, "まだ何も入っていません。\n右の「はじめかた」の ① から始めてください。")
            return
        missing = [p for p in [c.path for c in P.clips] + [v.path for v in P.voices]
                   + ([P.bgm.path] if P.bgm.path else []) if not os.path.exists(p)]
        if missing:
            QMessageBox.warning(self, APP_NAME, "見つからないファイルがあります：\n" + "\n".join(missing[:10]))
            return
        self.engine.pause()
        base = os.path.splitext(os.path.basename(self.path))[0] if self.path else "動画"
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
        try:
            cmd, total = build_command(P, out, work)
        except Exception as e:
            QMessageBox.critical(self, APP_NAME, f"準備でエラーが起きました：\n{e}")
            return
        dlg = QProgressDialog("動画を書き出しています…", "中止", 0, 1000, self)
        dlg.setWindowTitle(APP_NAME)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        proc = QProcess(self)
        self.proc = proc
        log: list[str] = []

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
            if code != 0:
                QMessageBox.critical(self, APP_NAME, "書き出しに失敗しました。\n\n" + "".join(log)[-1500:])
                return
            box = QMessageBox(self)
            box.setWindowTitle(APP_NAME)
            box.setText(f"動画ができました！\n{out}")
            open_btn = box.addButton("フォルダを開く", QMessageBox.ButtonRole.ActionRole)
            play_btn = box.addButton("再生する", QMessageBox.ButtonRole.ActionRole)
            box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == open_btn:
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

    def open_project(self, path=None):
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
