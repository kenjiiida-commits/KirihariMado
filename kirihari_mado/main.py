"""きりはり窓 — YouTube 向けのかんたん動画編集ソフト"""
from __future__ import annotations

import copy
import os
import shutil
import subprocess
import sys
import tempfile

from PySide6.QtCore import Qt, QUrl, QSettings, QProcess, QTimer
from PySide6.QtGui import QAction, QColor, QKeySequence, QPixmap, QShortcut, QIcon
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton,
    QScrollArea, QSlider, QSpinBox, QSplitter, QStackedWidget, QTabWidget,
    QToolBar, QVBoxLayout, QWidget, QLineEdit,
)

from . import APP_NAME, __version__
from .media import (AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, VOICE_EXT, ext, fmt_time,
                    probe, tools_ok, voicevox_text)
from .model import RESOLUTIONS, Bgm, Clip, Project, Telop, Voice
from .render import build_command, render_telop
from .timeline import Timeline

PROJECT_FILTER = "きりはり窓プロジェクト (*.kirihari)"
VIDEO_FILTER = "動画・画像 (" + " ".join("*" + e for e in sorted(VIDEO_EXT | IMAGE_EXT)) + ")"
VOICE_FILTER = "音声 (*.wav)"
AUDIO_FILTER = "音楽 (" + " ".join("*" + e for e in sorted(AUDIO_EXT)) + ")"


def time_spin(maximum: float = 36000.0) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setDecimals(2)
    s.setRange(0.0, maximum)
    s.setSingleStep(0.1)
    s.setSuffix(" 秒")
    return s


def percent_slider() -> QSlider:
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(0, 200)
    return s


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("kirihari-mado", "kirihari-mado")
        self.proj = Project()
        self.path = ""
        self.dirty = False
        self._loading = False
        self.workdir = tempfile.mkdtemp(prefix="kirihari-")
        self.mode = ("", -1)          # 再生中のもの: ("clip", i) / ("voice", i) / ("bgm", 0) / ("preview", 0)
        self._pending_seek = None
        self._stop_at = None
        self.proc: QProcess | None = None
        self.resize(1280, 820)
        self.setAcceptDrops(True)

        self._build_player()
        self._build_tabs()
        self._build_toolbar()

        self.timeline = Timeline()
        self.timeline.clicked.connect(self.on_timeline_click)
        self.timeline.moved.connect(self.on_timeline_moved)
        tl_scroll = QScrollArea()
        tl_scroll.setWidget(self.timeline)
        tl_scroll.setWidgetResizable(True)
        tl_scroll.setMinimumHeight(self.timeline.minimumHeight() + 20)
        zoom = QSlider(Qt.Orientation.Horizontal)
        zoom.setRange(4, 200)
        zoom.setValue(40)
        zoom.setMaximumWidth(200)
        zoom.valueChanged.connect(self.on_zoom)
        tl_box = QWidget()
        tl_l = QVBoxLayout(tl_box)
        tl_l.setContentsMargins(4, 0, 4, 4)
        head = QHBoxLayout()
        self.total_label = QLabel()
        head.addWidget(QLabel("タイムライン（声とテロップはドラッグで動かせます）"))
        head.addStretch()
        head.addWidget(self.total_label)
        head.addSpacing(20)
        head.addWidget(QLabel("拡大"))
        head.addWidget(zoom)
        tl_l.addLayout(head)
        tl_l.addWidget(tl_scroll)

        top = QSplitter(Qt.Orientation.Horizontal)
        top.addWidget(self.tabs)
        top.addWidget(self.player_box)
        top.setStretchFactor(0, 0)
        top.setStretchFactor(1, 1)
        top.setSizes([430, 850])
        main = QSplitter(Qt.Orientation.Vertical)
        main.addWidget(top)
        main.addWidget(tl_box)
        main.setStretchFactor(0, 1)
        self.setCentralWidget(main)

        QShortcut(QKeySequence(Qt.Key.Key_Space), self, activated=self.toggle_play)
        QShortcut(QKeySequence("I"), self, activated=self.set_in_here)
        QShortcut(QKeySequence("O"), self, activated=self.set_out_here)
        QShortcut(QKeySequence("S"), self, activated=self.split_here)
        QShortcut(QKeySequence.StandardKey.Save, self, activated=self.save)
        QShortcut(QKeySequence.StandardKey.Open, self, activated=self.open_project)

        self.set_project(Project())
        if not tools_ok():
            QTimer.singleShot(300, lambda: QMessageBox.warning(
                self, APP_NAME,
                "ffmpeg が見つかりません。\n端末で次のコマンドを実行してください：\n\nsudo apt install ffmpeg"))

    # ================================================================
    # 画面づくり
    # ================================================================
    def _build_toolbar(self):
        tb = QToolBar("メイン")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(tb)

        def act(text, slot, tip=""):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if tip:
                a.setToolTip(tip)
            tb.addAction(a)
            return a

        act("新規", self.new_project)
        act("開く", self.open_project)
        act("保存", self.save)
        act("名前を付けて保存", self.save_as)
        tb.addSeparator()
        act("＋ 動画・画像", self.add_clips)
        act("＋ 声（VOICEVOX）", self.add_voices)
        act("＋ テロップ", self.add_telop)
        act("♪ BGM", self.choose_bgm)
        tb.addSeparator()
        tb.addWidget(QLabel(" 大きさ: "))
        self.res_combo = QComboBox()
        self.res_combo.addItems(list(RESOLUTIONS.keys()))
        self.res_combo.currentTextChanged.connect(self.on_resolution)
        tb.addWidget(self.res_combo)
        tb.addSeparator()
        act("▶ 全体をプレビュー", self.make_preview, "テロップや BGM も入った完成形を小さく作って再生します")
        a = act("💾 動画を書き出す", self.export)
        f = a.font()
        f.setBold(True)
        a.setFont(f)

    def _build_player(self):
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.video = QVideoWidget()
        self.video.setMinimumSize(320, 180)
        self.player.setVideoOutput(self.video)
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setStyleSheet("background:#000; color:#aaa;")
        self.image_label.setMinimumSize(320, 180)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.video)
        self.stack.addWidget(self.image_label)

        self.now_label = QLabel("左の一覧から素材を選ぶと、ここで再生できます")
        self.play_btn = QPushButton("▶ 再生")
        self.play_btn.clicked.connect(self.toggle_play)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.sliderMoved.connect(lambda v: self.player.setPosition(v))
        self.time_label = QLabel("0:00.00 / 0:00.00")

        self.in_btn = QPushButton("[ ここから使う (I)")
        self.out_btn = QPushButton("ここまで使う (O) ]")
        self.split_btn = QPushButton("✂ ここで分割 (S)")
        self.in_btn.clicked.connect(self.set_in_here)
        self.out_btn.clicked.connect(self.set_out_here)
        self.split_btn.clicked.connect(self.split_here)
        tele_btn = QPushButton("＋ ここにテロップ")
        tele_btn.clicked.connect(self.add_telop)

        row1 = QHBoxLayout()
        row1.addWidget(self.play_btn)
        row1.addWidget(self.seek, 1)
        row1.addWidget(self.time_label)
        row2 = QHBoxLayout()
        for w in (self.in_btn, self.out_btn, self.split_btn):
            row2.addWidget(w)
        row2.addStretch()
        row2.addWidget(tele_btn)

        self.player_box = QWidget()
        l = QVBoxLayout(self.player_box)
        l.addWidget(self.now_label)
        l.addWidget(self.stack, 1)
        l.addLayout(row1)
        l.addLayout(row2)

        self.player.positionChanged.connect(self.on_position)
        self.player.durationChanged.connect(lambda d: self.seek.setRange(0, d))
        self.player.mediaStatusChanged.connect(self.on_media_status)
        self.player.playbackStateChanged.connect(self.on_play_state)

    def _build_tabs(self):
        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(380)
        self.tabs.addTab(self._tab_clips(), "① 素材")
        self.tabs.addTab(self._tab_voices(), "② 声")
        self.tabs.addTab(self._tab_telops(), "③ テロップ")
        self.tabs.addTab(self._tab_bgm(), "④ BGM")

    @staticmethod
    def _btn_row(*pairs):
        row = QHBoxLayout()
        for text, slot in pairs:
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        return row

    # ---- ① 素材 ----
    def _tab_clips(self):
        w = QWidget()
        l = QVBoxLayout(w)
        l.addWidget(QLabel("上から順番につながります。いらない所は「分割」して「削除」。"))
        self.clip_list = QListWidget()
        self.clip_list.currentRowChanged.connect(self.on_clip_selected)
        l.addWidget(self.clip_list, 1)
        l.addLayout(self._btn_row(("追加", self.add_clips), ("削除", self.del_clip),
                                  ("↑", lambda: self.move_clip(-1)), ("↓", lambda: self.move_clip(1)),
                                  ("複製", self.dup_clip)))
        g = QGroupBox("選んだ素材")
        f = QFormLayout(g)
        self.clip_in = time_spin()
        self.clip_out = time_spin()
        self.clip_img_len = time_spin(3600)
        self.clip_img_len.setMinimum(0.1)
        self.clip_len_label = QLabel()
        self.clip_vol = percent_slider()
        self.clip_vol_label = QLabel()
        f.addRow("使い始め", self.clip_in)
        f.addRow("使い終わり", self.clip_out)
        f.addRow("表示する長さ", self.clip_img_len)
        f.addRow("使う長さ", self.clip_len_label)
        vrow = QHBoxLayout()
        vrow.addWidget(self.clip_vol, 1)
        vrow.addWidget(self.clip_vol_label)
        f.addRow("素材の音量", vrow)
        self.clip_form = f
        self.clip_group = g
        l.addWidget(g)
        self.clip_in.valueChanged.connect(self.on_clip_edit)
        self.clip_out.valueChanged.connect(self.on_clip_edit)
        self.clip_img_len.valueChanged.connect(self.on_clip_edit)
        self.clip_vol.valueChanged.connect(self.on_clip_edit)
        return w

    # ---- ② 声 ----
    def _tab_voices(self):
        w = QWidget()
        l = QVBoxLayout(w)
        l.addWidget(QLabel("VOICEVOX で書き出した .wav を追加すると、順番に並びます。\n"
                           "セリフ（同名の .txt かファイル名）からテロップも自動で作れます。"))
        self.voice_list = QListWidget()
        self.voice_list.currentRowChanged.connect(self.on_voice_selected)
        self.voice_list.itemDoubleClicked.connect(lambda _: self.play_voice())
        l.addWidget(self.voice_list, 1)
        l.addLayout(self._btn_row(("追加", self.add_voices), ("削除", self.del_voice),
                                  ("▶ 聞く", self.play_voice)))
        opt = QHBoxLayout()
        self.auto_telop = QCheckBox("追加するときテロップも作る")
        self.auto_telop.setChecked(True)
        opt.addWidget(self.auto_telop)
        l.addLayout(opt)
        arr = QHBoxLayout()
        self.voice_gap = time_spin(10)
        self.voice_gap.setValue(0.3)
        b = QPushButton("すき間をそろえて並べ直す")
        b.clicked.connect(self.rearrange_voices)
        arr.addWidget(QLabel("すき間"))
        arr.addWidget(self.voice_gap)
        arr.addWidget(b)
        l.addLayout(arr)
        g = QGroupBox("選んだ声")
        f = QFormLayout(g)
        self.voice_start = time_spin()
        self.voice_text = QLineEdit()
        self.voice_vol = percent_slider()
        self.voice_vol_label = QLabel()
        f.addRow("始まる時間", self.voice_start)
        f.addRow("セリフ", self.voice_text)
        vrow = QHBoxLayout()
        vrow.addWidget(self.voice_vol, 1)
        vrow.addWidget(self.voice_vol_label)
        f.addRow("音量", vrow)
        self.voice_group = g
        l.addWidget(g)
        self.voice_start.valueChanged.connect(self.on_voice_edit)
        self.voice_text.textEdited.connect(self.on_voice_edit)
        self.voice_vol.valueChanged.connect(self.on_voice_edit)
        return w

    # ---- ③ テロップ ----
    def _tab_telops(self):
        w = QWidget()
        l = QVBoxLayout(w)
        self.telop_list = QListWidget()
        self.telop_list.currentRowChanged.connect(self.on_telop_selected)
        l.addWidget(self.telop_list, 1)
        l.addLayout(self._btn_row(("再生位置に追加", self.add_telop), ("削除", self.del_telop),
                                  ("この見た目を全部に", self.apply_style_all)))
        g = QGroupBox("選んだテロップ")
        f = QFormLayout(g)
        self.tp_text = QPlainTextEdit()
        self.tp_text.setFixedHeight(60)
        self.tp_start = time_spin()
        self.tp_end = time_spin()
        self.tp_link = QLabel()
        self.tp_unlink = QPushButton("声と切り離す")
        self.tp_unlink.clicked.connect(self.unlink_telop)
        self.tp_pos = QComboBox()
        self.tp_pos.addItems(["下", "上", "真ん中"])
        self.tp_size = QSpinBox()
        self.tp_size.setRange(16, 240)
        self.tp_color = QPushButton()
        self.tp_outline = QPushButton()
        self.tp_box = QCheckBox("うしろに半透明の帯")
        self.tp_color.clicked.connect(lambda: self.pick_color("color"))
        self.tp_outline.clicked.connect(lambda: self.pick_color("outline"))
        f.addRow("文字", self.tp_text)
        f.addRow("出る時間", self.tp_start)
        f.addRow("消える時間", self.tp_end)
        lrow = QHBoxLayout()
        lrow.addWidget(self.tp_link, 1)
        lrow.addWidget(self.tp_unlink)
        f.addRow(lrow)
        self.tp_link_row = lrow
        self.tp_form = f
        f.addRow("場所", self.tp_pos)
        f.addRow("大きさ", self.tp_size)
        crow = QHBoxLayout()
        crow.addWidget(QLabel("文字色"))
        crow.addWidget(self.tp_color)
        crow.addWidget(QLabel("ふち"))
        crow.addWidget(self.tp_outline)
        f.addRow(crow)
        f.addRow(self.tp_box)
        self.tp_preview = QLabel()
        self.tp_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.tp_preview.setMinimumHeight(60)
        self.tp_preview.setStyleSheet("background:#5a7a5a;")
        f.addRow(self.tp_preview)
        self.telop_group = g
        l.addWidget(g)
        self.tp_text.textChanged.connect(self.on_telop_edit)
        for s in (self.tp_start, self.tp_end):
            s.valueChanged.connect(self.on_telop_edit)
        self.tp_pos.currentIndexChanged.connect(self.on_telop_edit)
        self.tp_size.valueChanged.connect(self.on_telop_edit)
        self.tp_box.toggled.connect(self.on_telop_edit)
        return w

    # ---- ④ BGM ----
    def _tab_bgm(self):
        w = QWidget()
        l = QVBoxLayout(w)
        self.bgm_label = QLabel("BGM：なし")
        self.bgm_label.setWordWrap(True)
        l.addWidget(self.bgm_label)
        l.addLayout(self._btn_row(("選ぶ", self.choose_bgm), ("外す", self.clear_bgm),
                                  ("▶ 聞く", self.play_bgm)))
        g = QGroupBox("BGM の設定")
        f = QFormLayout(g)
        self.bgm_vol = QSlider(Qt.Orientation.Horizontal)
        self.bgm_vol.setRange(0, 100)
        self.bgm_vol_label = QLabel()
        vrow = QHBoxLayout()
        vrow.addWidget(self.bgm_vol, 1)
        vrow.addWidget(self.bgm_vol_label)
        self.bgm_fade = time_spin(30)
        self.bgm_duck = QCheckBox("声が出ている間は BGM を小さくする")
        f.addRow("音量", vrow)
        f.addRow("最後のフェードアウト", self.bgm_fade)
        f.addRow(self.bgm_duck)
        l.addWidget(g)
        l.addWidget(QLabel("BGM は動画の長さに合わせて自動でくり返し・カットされます。\n"
                           "※ YouTube に出すときは、使ってよい音源（著作権フリー等）を選んでください。"))
        l.addStretch()
        self.bgm_vol.valueChanged.connect(self.on_bgm_edit)
        self.bgm_fade.valueChanged.connect(self.on_bgm_edit)
        self.bgm_duck.toggled.connect(self.on_bgm_edit)
        return w

    # ================================================================
    # 全体の更新
    # ================================================================
    def set_project(self, p: Project, path: str = ""):
        self.player.stop()
        self.player.setSource(QUrl())
        self.mode = ("", -1)
        self.proj = p
        self.path = path
        self.dirty = False
        self.timeline.set_project(p)
        self._loading = True
        for name, (w, h) in RESOLUTIONS.items():
            if (w, h) == (p.width, p.height):
                self.res_combo.setCurrentText(name)
        self._loading = False
        self.refresh_all()

    def mark_dirty(self):
        self.dirty = True
        self.update_title()

    def update_title(self):
        name = os.path.basename(self.path) if self.path else "無題"
        self.setWindowTitle(f"{'● ' if self.dirty else ''}{name} — {APP_NAME} {__version__}")

    def refresh_all(self):
        self.refresh_clips()
        self.refresh_voices()
        self.refresh_telops()
        self.refresh_bgm()
        self.refresh_timeline()
        self.update_title()

    def refresh_timeline(self):
        self.timeline.relayout()
        self.total_label.setText(f"全体の長さ {fmt_time(self.proj.total_length())}")

    @staticmethod
    def _fill_list(lw: QListWidget, texts: list[str], keep: int | None = None):
        row = lw.currentRow() if keep is None else keep
        lw.blockSignals(True)
        lw.clear()
        for t in texts:
            lw.addItem(QListWidgetItem(t))
        lw.blockSignals(False)
        if 0 <= row < lw.count():
            lw.setCurrentRow(row)
        elif lw.count():
            lw.setCurrentRow(lw.count() - 1)
        else:
            lw.setCurrentRow(-1)
            # 空のときも編集欄を更新
            lw.currentRowChanged.emit(-1)

    def refresh_clips(self, keep=None):
        texts = []
        for i, c in enumerate(self.proj.clips):
            icon = "🖼" if c.kind == "image" else "🎬"
            texts.append(f"{i + 1}. {icon} {os.path.basename(c.path)}  （{fmt_time(c.length)}）")
        self._fill_list(self.clip_list, texts, keep)
        self.on_clip_selected(self.clip_list.currentRow())

    def refresh_voices(self, keep=None):
        texts = [f"{fmt_time(v.start)}  {v.text or os.path.basename(v.path)}" for v in self.proj.voices]
        self._fill_list(self.voice_list, texts, keep)
        self.on_voice_selected(self.voice_list.currentRow())

    def refresh_telops(self, keep=None):
        texts = [f"{fmt_time(t.start)}〜{fmt_time(t.end)}  {'🔗' if t.voice_uid else ''}{t.text.replace(chr(10), ' ')}"
                 for t in self.proj.telops]
        self._fill_list(self.telop_list, texts, keep)
        self.on_telop_selected(self.telop_list.currentRow())

    def refresh_bgm(self):
        b = self.proj.bgm
        self._loading = True
        self.bgm_label.setText(f"BGM：{os.path.basename(b.path)}" if b.path else "BGM：なし")
        self.bgm_vol.setValue(int(round(b.volume * 100)))
        self.bgm_vol_label.setText(f"{int(round(b.volume * 100))}%")
        self.bgm_fade.setValue(b.fade_out)
        self.bgm_duck.setChecked(b.duck)
        self._loading = False

    def _update_list_text(self, lw: QListWidget, row: int, text: str):
        it = lw.item(row)
        if it:
            it.setText(text)

    # ================================================================
    # ① 素材
    # ================================================================
    def _last_dir(self, key):
        return self.settings.value(f"dir/{key}", os.path.expanduser("~"))

    def _remember_dir(self, key, path):
        self.settings.setValue(f"dir/{key}", os.path.dirname(path))

    def add_clips(self, files=None):
        if not files:
            files, _ = QFileDialog.getOpenFileNames(self, "動画・画像を選ぶ", self._last_dir("clip"), VIDEO_FILTER)
        if not files:
            return
        self._remember_dir("clip", files[0])
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        bad = []
        try:
            for f in files:
                if ext(f) in IMAGE_EXT:
                    self.proj.clips.append(Clip(f, kind="image", in_s=0, out_s=5, src_duration=0))
                    continue
                info = probe(f)
                if not info["has_video"] or info["duration"] <= 0:
                    bad.append(os.path.basename(f))
                    continue
                self.proj.clips.append(Clip(f, kind="video", in_s=0, out_s=info["duration"],
                                            src_duration=info["duration"], has_audio=info["has_audio"]))
        finally:
            QApplication.restoreOverrideCursor()
        if bad:
            QMessageBox.warning(self, APP_NAME, "読み込めなかったファイル：\n" + "\n".join(bad))
        self.mark_dirty()
        self.refresh_clips(keep=len(self.proj.clips) - 1)
        self.refresh_timeline()
        self.tabs.setCurrentIndex(0)

    def cur_clip(self):
        i = self.clip_list.currentRow()
        return (i, self.proj.clips[i]) if 0 <= i < len(self.proj.clips) else (-1, None)

    def on_clip_selected(self, row):
        i, c = self.cur_clip()
        self.clip_group.setEnabled(c is not None)
        if c is None:
            return
        self._loading = True
        is_img = c.kind == "image"
        for wdg in (self.clip_in, self.clip_out):
            self.clip_form.setRowVisible(wdg, not is_img)
        self.clip_form.setRowVisible(self.clip_img_len, is_img)
        self.clip_out.setMaximum(c.src_duration if not is_img else 36000)
        self.clip_in.setMaximum(max(0.0, c.out_s - 0.05))
        self.clip_in.setValue(c.in_s)
        self.clip_out.setValue(c.out_s)
        self.clip_img_len.setValue(c.length)
        self.clip_len_label.setText(fmt_time(c.length))
        self.clip_vol.setValue(int(round(c.volume * 100)))
        self.clip_vol.setEnabled(c.has_audio)
        self.clip_vol_label.setText(f"{int(round(c.volume * 100))}%" if c.has_audio else "音なし")
        self._loading = False
        self.timeline.set_selection("clip", i)
        if self.mode != ("clip", i) or self.player.source().toLocalFile() != c.path:
            self.load_clip(i)

    def on_clip_edit(self):
        if self._loading:
            return
        i, c = self.cur_clip()
        if c is None:
            return
        if c.kind == "image":
            c.in_s, c.out_s = 0.0, self.clip_img_len.value()
        else:
            c.in_s = min(self.clip_in.value(), c.src_duration - 0.05)
            c.out_s = max(self.clip_out.value(), c.in_s + 0.05)
            self._loading = True
            self.clip_in.setMaximum(max(0.0, c.out_s - 0.05))
            self._loading = False
        c.volume = self.clip_vol.value() / 100
        self.clip_vol_label.setText(f"{self.clip_vol.value()}%" if c.has_audio else "音なし")
        self.clip_len_label.setText(fmt_time(c.length))
        icon = "🖼" if c.kind == "image" else "🎬"
        self._update_list_text(self.clip_list, i, f"{i + 1}. {icon} {os.path.basename(c.path)}  （{fmt_time(c.length)}）")
        self.mark_dirty()
        self.refresh_timeline()

    def del_clip(self):
        i, c = self.cur_clip()
        if c is None:
            return
        del self.proj.clips[i]
        self.mode = ("", -1)
        self.mark_dirty()
        self.refresh_clips(keep=min(i, len(self.proj.clips) - 1))
        self.refresh_timeline()

    def move_clip(self, d):
        i, c = self.cur_clip()
        j = i + d
        if c is None or not (0 <= j < len(self.proj.clips)):
            return
        cl = self.proj.clips
        cl[i], cl[j] = cl[j], cl[i]
        self.mode = ("", -1)
        self.mark_dirty()
        self.refresh_clips(keep=j)
        self.refresh_timeline()

    def dup_clip(self):
        i, c = self.cur_clip()
        if c is None:
            return
        n = copy.deepcopy(c)
        n.uid = Clip(c.path).uid
        self.proj.clips.insert(i + 1, n)
        self.mark_dirty()
        self.refresh_clips(keep=i + 1)
        self.refresh_timeline()

    def _clip_pos_s(self):
        return self.player.position() / 1000.0

    def set_in_here(self):
        i, c = self.cur_clip()
        if c is None or c.kind != "video" or self.mode != ("clip", i):
            return
        self.clip_in.setValue(min(self._clip_pos_s(), c.out_s - 0.05))

    def set_out_here(self):
        i, c = self.cur_clip()
        if c is None or c.kind != "video" or self.mode != ("clip", i):
            return
        self.clip_out.setValue(max(self._clip_pos_s(), c.in_s + 0.05))

    def split_here(self):
        i, c = self.cur_clip()
        if c is None or self.mode != ("clip", i):
            return
        if c.kind == "image":
            QMessageBox.information(self, APP_NAME, "画像は「表示する長さ」で調整してください。")
            return
        p = self._clip_pos_s()
        if not (c.in_s + 0.05 < p < c.out_s - 0.05):
            QMessageBox.information(self, APP_NAME, "使っている範囲の中で再生位置を決めてから押してください。")
            return
        n = copy.deepcopy(c)
        n.uid = Clip(c.path).uid
        c.out_s = p
        n.in_s = p
        self.proj.clips.insert(i + 1, n)
        self.mark_dirty()
        self.mode = ("", -1)
        self.refresh_clips(keep=i + 1)
        self.refresh_timeline()

    # ================================================================
    # ② 声
    # ================================================================
    def add_voices(self, files=None):
        if not files:
            files, _ = QFileDialog.getOpenFileNames(self, "声（VOICEVOX の .wav）を選ぶ", self._last_dir("voice"), VOICE_FILTER)
        if not files:
            return
        self._remember_dir("voice", files[0])
        gap = self.voice_gap.value()
        start = max([v.end for v in self.proj.voices], default=-gap) + gap
        start = max(0.0, start)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for f in sorted(files):
                info = probe(f)
                if info["duration"] <= 0:
                    continue
                v = Voice(f, start=round(start, 2), length=info["duration"], text=voicevox_text(f))
                self.proj.voices.append(v)
                if self.auto_telop.isChecked() and v.text:
                    tmpl = self.proj.telops[-1] if self.proj.telops else Telop(box=True)
                    t = Telop(text=v.text, start=v.start, end=v.end, position=tmpl.position, size=tmpl.size,
                              color=tmpl.color, outline=tmpl.outline, box=tmpl.box, voice_uid=v.uid)
                    self.proj.telops.append(t)
                start = v.end + gap
        finally:
            QApplication.restoreOverrideCursor()
        self.proj.telops.sort(key=lambda t: t.start)
        self.mark_dirty()
        self.refresh_voices(keep=len(self.proj.voices) - 1)
        self.refresh_telops()
        self.refresh_timeline()
        self.tabs.setCurrentIndex(1)

    def cur_voice(self):
        i = self.voice_list.currentRow()
        return (i, self.proj.voices[i]) if 0 <= i < len(self.proj.voices) else (-1, None)

    def on_voice_selected(self, row):
        i, v = self.cur_voice()
        self.voice_group.setEnabled(v is not None)
        if v is None:
            return
        self._loading = True
        self.voice_start.setValue(v.start)
        self.voice_text.setText(v.text)
        self.voice_vol.setValue(int(round(v.volume * 100)))
        self.voice_vol_label.setText(f"{int(round(v.volume * 100))}%")
        self._loading = False
        self.timeline.set_selection("voice", i)

    def on_voice_edit(self):
        if self._loading:
            return
        i, v = self.cur_voice()
        if v is None:
            return
        old_text = v.text
        v.start = self.voice_start.value()
        v.text = self.voice_text.text()
        v.volume = self.voice_vol.value() / 100
        self.voice_vol_label.setText(f"{self.voice_vol.value()}%")
        for t in self.proj.telops:
            if t.voice_uid == v.uid and t.text == old_text:
                t.text = v.text
        self.proj.sync_linked_telops()
        self._update_list_text(self.voice_list, i, f"{fmt_time(v.start)}  {v.text or os.path.basename(v.path)}")
        self.mark_dirty()
        self.refresh_telops()
        self.refresh_timeline()

    def del_voice(self):
        i, v = self.cur_voice()
        if v is None:
            return
        linked = [t for t in self.proj.telops if t.voice_uid == v.uid]
        if linked:
            r = QMessageBox.question(self, APP_NAME, "この声とつながったテロップも消しますか？",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r == QMessageBox.StandardButton.Yes:
                self.proj.telops = [t for t in self.proj.telops if t.voice_uid != v.uid]
        del self.proj.voices[i]
        self.proj.sync_linked_telops()
        self.mark_dirty()
        self.refresh_voices(keep=min(i, len(self.proj.voices) - 1))
        self.refresh_telops()
        self.refresh_timeline()

    def rearrange_voices(self):
        if not self.proj.voices:
            return
        gap = self.voice_gap.value()
        self.proj.voices.sort(key=lambda v: v.start)
        t = self.proj.voices[0].start
        for v in self.proj.voices:
            v.start = round(t, 2)
            t = v.end + gap
        self.proj.sync_linked_telops()
        self.proj.telops.sort(key=lambda t: t.start)
        self.mark_dirty()
        self.refresh_voices()
        self.refresh_telops()
        self.refresh_timeline()

    def play_voice(self):
        i, v = self.cur_voice()
        if v is not None:
            self.play_file(v.path, ("voice", i), f"声：{v.text or os.path.basename(v.path)}")

    # ================================================================
    # ③ テロップ
    # ================================================================
    def timeline_now(self) -> float:
        kind, i = self.mode
        pos = self.player.position() / 1000.0
        if kind == "clip" and 0 <= i < len(self.proj.clips):
            c = self.proj.clips[i]
            if c.kind == "image":
                return self.proj.clip_offset(i)
            return self.proj.clip_offset(i) + min(max(0.0, pos - c.in_s), c.length)
        if kind == "voice" and 0 <= i < len(self.proj.voices):
            return self.proj.voices[i].start + pos
        if kind == "preview":
            return pos
        return self.timeline.cursor_t

    def add_telop(self):
        t0 = round(self.timeline_now(), 2)
        tmpl = self.proj.telops[-1] if self.proj.telops else Telop()
        t = Telop(text="テロップ", start=t0, end=t0 + 3, position=tmpl.position, size=tmpl.size,
                  color=tmpl.color, outline=tmpl.outline, box=tmpl.box)
        self.proj.telops.append(t)
        self.proj.telops.sort(key=lambda x: x.start)
        self.mark_dirty()
        self.refresh_telops(keep=self.proj.telops.index(t))
        self.refresh_timeline()
        self.tabs.setCurrentIndex(2)
        self.tp_text.setFocus()
        self.tp_text.selectAll()

    def cur_telop(self):
        i = self.telop_list.currentRow()
        return (i, self.proj.telops[i]) if 0 <= i < len(self.proj.telops) else (-1, None)

    def _set_color_btn(self, btn, col):
        btn.setText(col)
        fg = "#000" if QColor(col).lightness() > 128 else "#fff"
        btn.setStyleSheet(f"background:{col}; color:{fg};")

    def on_telop_selected(self, row):
        i, t = self.cur_telop()
        self.telop_group.setEnabled(t is not None)
        if t is None:
            self.tp_preview.clear()
            return
        self._loading = True
        self.tp_text.setPlainText(t.text)
        self.tp_start.setValue(t.start)
        self.tp_end.setValue(t.end)
        linked = bool(t.voice_uid)
        self.tp_start.setEnabled(not linked)
        self.tp_end.setEnabled(not linked)
        self.tp_link.setText("🔗 声とつながっています（時間は声に合わせて動きます）" if linked else "")
        self.tp_link.setWordWrap(True)
        self.tp_form.setRowVisible(self.tp_link_row, linked)
        self.tp_pos.setCurrentIndex({"bottom": 0, "top": 1, "center": 2}.get(t.position, 0))
        self.tp_size.setValue(t.size)
        self._set_color_btn(self.tp_color, t.color)
        self._set_color_btn(self.tp_outline, t.outline)
        self.tp_box.setChecked(t.box)
        self._loading = False
        self.timeline.set_selection("telop", i)
        self.update_telop_preview()

    def on_telop_edit(self):
        if self._loading:
            return
        i, t = self.cur_telop()
        if t is None:
            return
        t.text = self.tp_text.toPlainText()
        if not t.voice_uid:
            t.start = self.tp_start.value()
            t.end = max(self.tp_end.value(), t.start + 0.1)
        t.position = ["bottom", "top", "center"][self.tp_pos.currentIndex()]
        t.size = self.tp_size.value()
        t.box = self.tp_box.isChecked()
        self._update_list_text(self.telop_list, i,
                               f"{fmt_time(t.start)}〜{fmt_time(t.end)}  {'🔗' if t.voice_uid else ''}{t.text.replace(chr(10), ' ')}")
        self.mark_dirty()
        self.refresh_timeline()
        self.update_telop_preview()

    def update_telop_preview(self):
        i, t = self.cur_telop()
        if t is None:
            return
        png = os.path.join(self.workdir, "telop_preview.png")
        try:
            render_telop(t, 960, 540, png)
            pm = QPixmap(png)
            maxw = max(100, self.tp_preview.width() - 8)
            if pm.width() > maxw:
                pm = pm.scaledToWidth(maxw, Qt.TransformationMode.SmoothTransformation)
            self.tp_preview.setPixmap(pm)
        except Exception:
            self.tp_preview.setText("（見本を表示できません）")

    def pick_color(self, which):
        i, t = self.cur_telop()
        if t is None:
            return
        c = QColorDialog.getColor(QColor(getattr(t, which)), self, "色を選ぶ")
        if c.isValid():
            setattr(t, which, c.name())
            self._set_color_btn(self.tp_color if which == "color" else self.tp_outline, c.name())
            self.mark_dirty()
            self.update_telop_preview()

    def del_telop(self):
        i, t = self.cur_telop()
        if t is None:
            return
        del self.proj.telops[i]
        self.mark_dirty()
        self.refresh_telops(keep=min(i, len(self.proj.telops) - 1))
        self.refresh_timeline()

    def unlink_telop(self):
        i, t = self.cur_telop()
        if t is not None:
            t.voice_uid = ""
            self.mark_dirty()
            self.refresh_telops(keep=i)

    def apply_style_all(self):
        i, t = self.cur_telop()
        if t is None:
            return
        for o in self.proj.telops:
            o.position, o.size, o.color, o.outline, o.box = t.position, t.size, t.color, t.outline, t.box
        self.mark_dirty()
        QMessageBox.information(self, APP_NAME, f"{len(self.proj.telops)} 個のテロップを同じ見た目にしました。")

    # ================================================================
    # ④ BGM
    # ================================================================
    def choose_bgm(self, path=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "BGM を選ぶ", self._last_dir("bgm"), AUDIO_FILTER)
        if not path:
            return
        self._remember_dir("bgm", path)
        self.proj.bgm.path = path
        self.mark_dirty()
        self.refresh_bgm()
        self.refresh_timeline()
        self.tabs.setCurrentIndex(3)

    def clear_bgm(self):
        self.proj.bgm.path = ""
        self.mark_dirty()
        self.refresh_bgm()
        self.refresh_timeline()

    def on_bgm_edit(self):
        if self._loading:
            return
        b = self.proj.bgm
        b.volume = self.bgm_vol.value() / 100
        b.fade_out = self.bgm_fade.value()
        b.duck = self.bgm_duck.isChecked()
        self.bgm_vol_label.setText(f"{self.bgm_vol.value()}%")
        if self.mode[0] == "bgm":
            self.audio.setVolume(min(1.0, b.volume * 2))
        self.mark_dirty()

    def play_bgm(self):
        if self.proj.bgm.path:
            self.play_file(self.proj.bgm.path, ("bgm", 0), "BGM：" + os.path.basename(self.proj.bgm.path))
            self.audio.setVolume(min(1.0, self.proj.bgm.volume * 2))

    # ================================================================
    # 再生
    # ================================================================
    def play_file(self, path, mode, label, start_s=0.0, autoplay=True):
        self.mode = mode
        self.audio.setVolume(1.0)
        self.stack.setCurrentWidget(self.video)
        self.now_label.setText(label)
        self._pending_seek = (start_s, autoplay)
        self._stop_at = None
        self.player.setSource(QUrl.fromLocalFile(path))
        self._set_clip_buttons(False)

    def _set_clip_buttons(self, on):
        for b in (self.in_btn, self.out_btn, self.split_btn):
            b.setEnabled(on)

    def load_clip(self, i, seek_s=None, autoplay=False):
        c = self.proj.clips[i]
        self.mode = ("clip", i)
        if c.kind == "image":
            self.player.stop()
            self.player.setSource(QUrl())
            pm = QPixmap(c.path)
            if not pm.isNull():
                pm = pm.scaled(self.stack.size(), Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
            self.image_label.setPixmap(pm)
            self.stack.setCurrentWidget(self.image_label)
            self.now_label.setText(f"素材 {i + 1}：{os.path.basename(c.path)}（画像）")
            self._set_clip_buttons(False)
            self.timeline.set_cursor(self.proj.clip_offset(i))
            return
        self.stack.setCurrentWidget(self.video)
        self.audio.setVolume(min(1.0, c.volume))
        self.now_label.setText(f"素材 {i + 1}：{os.path.basename(c.path)}")
        self._pending_seek = (c.in_s if seek_s is None else seek_s, autoplay)
        self._stop_at = None
        self.player.setSource(QUrl.fromLocalFile(c.path))
        self._set_clip_buttons(True)

    def on_media_status(self, st):
        if st in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia) and self._pending_seek:
            pos, autoplay = self._pending_seek
            self._pending_seek = None
            self.player.setPosition(int(pos * 1000))
            if autoplay:
                self.player.play()
            else:
                self.player.pause()

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            return
        kind, i = self.mode
        if kind == "clip" and 0 <= i < len(self.proj.clips):
            c = self.proj.clips[i]
            if c.kind == "video":
                pos = self.player.position() / 1000
                if pos < c.in_s - 0.05 or pos >= c.out_s - 0.05:
                    self.player.setPosition(int(c.in_s * 1000))
                self._stop_at = c.out_s
        if not self.player.source().isEmpty():
            self.player.play()

    def on_play_state(self, st):
        playing = st == QMediaPlayer.PlaybackState.PlayingState
        self.play_btn.setText("⏸ 一時停止" if playing else "▶ 再生")

    def on_position(self, ms):
        if not self.seek.isSliderDown():
            self.seek.setValue(ms)
        self.time_label.setText(f"{fmt_time(ms / 1000)} / {fmt_time(self.player.duration() / 1000)}")
        if self._stop_at is not None and ms / 1000 >= self._stop_at:
            self._stop_at = None
            self.player.pause()
        self.timeline.set_cursor(self.timeline_now())

    # ================================================================
    # タイムライン
    # ================================================================
    def on_zoom(self, v):
        self.timeline.pps = float(v)
        self.timeline.relayout()

    def on_timeline_click(self, kind, idx, t):
        if kind == "clip":
            self.tabs.setCurrentIndex(0)
            c = self.proj.clips[idx]
            src = c.in_s + (t - self.proj.clip_offset(idx))
            self.clip_list.setCurrentRow(idx)
            if c.kind == "video":
                self.load_clip(idx, seek_s=src)
        elif kind == "voice":
            self.tabs.setCurrentIndex(1)
            self.voice_list.setCurrentRow(idx)
        elif kind == "telop":
            self.tabs.setCurrentIndex(2)
            self.telop_list.setCurrentRow(idx)
        elif kind == "bgm":
            self.tabs.setCurrentIndex(3)
        else:
            # 空いている所：その時間の素材を表示
            acc = 0.0
            for i, c in enumerate(self.proj.clips):
                if acc <= t < acc + c.length:
                    self.clip_list.setCurrentRow(i)
                    if c.kind == "video":
                        self.load_clip(i, seek_s=c.in_s + (t - acc))
                    break
                acc += c.length
        self.timeline.set_cursor(t)

    def on_timeline_moved(self):
        self.proj.telops.sort(key=lambda t: t.start)
        self.mark_dirty()
        self.refresh_voices()
        self.refresh_telops()
        self.refresh_timeline()

    def on_resolution(self, name):
        if self._loading:
            return
        self.proj.width, self.proj.height = RESOLUTIONS[name]
        self.mark_dirty()

    # ================================================================
    # 書き出し
    # ================================================================
    def _check_ready(self) -> bool:
        if not tools_ok():
            QMessageBox.warning(self, APP_NAME, "ffmpeg が見つかりません。\nsudo apt install ffmpeg で入れてください。")
            return False
        if not (self.proj.clips or self.proj.voices or self.proj.telops):
            QMessageBox.information(self, APP_NAME, "まず「＋ 動画・画像」か「＋ 声」で素材を入れてください。")
            return False
        missing = [p for p in [c.path for c in self.proj.clips] + [v.path for v in self.proj.voices]
                   + ([self.proj.bgm.path] if self.proj.bgm.path else []) if not os.path.exists(p)]
        if missing:
            QMessageBox.warning(self, APP_NAME, "見つからないファイルがあります：\n" + "\n".join(missing[:10]))
            return False
        return True

    def make_preview(self):
        if not self._check_ready():
            return
        self.player.stop()
        self.player.setSource(QUrl())
        out = os.path.join(self.workdir, "preview.mp4")
        self._run_ffmpeg(out, preview=True)

    def export(self):
        if not self._check_ready():
            return
        base = os.path.splitext(os.path.basename(self.path))[0] if self.path else "動画"
        start_dir = self.settings.value("dir/export", os.path.expanduser("~/ビデオ")
                                        if os.path.isdir(os.path.expanduser("~/ビデオ")) else os.path.expanduser("~"))
        out, _ = QFileDialog.getSaveFileName(self, "動画の保存先", os.path.join(start_dir, base + ".mp4"), "MP4 動画 (*.mp4)")
        if not out:
            return
        if not out.lower().endswith(".mp4"):
            out += ".mp4"
        self.settings.setValue("dir/export", os.path.dirname(out))
        self._run_ffmpeg(out, preview=False)

    def _run_ffmpeg(self, out, preview):
        work = tempfile.mkdtemp(dir=self.workdir)
        try:
            cmd, total = build_command(self.proj, out, work, preview=preview)
        except Exception as e:
            QMessageBox.critical(self, APP_NAME, f"準備でエラーが起きました：\n{e}")
            return
        title = "プレビューを作っています…" if preview else "動画を書き出しています…"
        dlg = QProgressDialog(title, "中止", 0, 1000, self)
        dlg.setWindowTitle(APP_NAME)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        proc = QProcess(self)
        self.proc = proc
        log: list[str] = []

        def on_out():
            data = bytes(proc.readAllStandardOutput()).decode(errors="ignore")
            for line in data.splitlines():
                if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                    try:
                        us = int(line.split("=", 1)[1])
                        dlg.setValue(min(999, int(us / 1e6 / total * 1000)))
                    except ValueError:
                        pass

        def on_err():
            log.append(bytes(proc.readAllStandardError()).decode(errors="ignore"))
            del log[:-50]

        def on_done(code, status):
            self.proc = None
            dlg.reset()
            if dlg.wasCanceled():
                return
            if code != 0:
                tail = "".join(log)[-1500:]
                QMessageBox.critical(self, APP_NAME, "書き出しに失敗しました。\n\n" + tail)
                return
            if preview:
                self.play_file(out, ("preview", 0), "全体のプレビュー（小さめの画質です）")
            else:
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
                    self.play_file(out, ("preview", 0), "書き出した動画：" + os.path.basename(out))

        proc.readyReadStandardOutput.connect(on_out)
        proc.readyReadStandardError.connect(on_err)
        proc.finished.connect(on_done)
        dlg.canceled.connect(proc.kill)
        proc.start(cmd[0], cmd[1:])

    # ================================================================
    # ファイル
    # ================================================================
    def maybe_save(self) -> bool:
        if not self.dirty:
            return True
        r = QMessageBox.question(self, APP_NAME, "変更が保存されていません。保存しますか？",
                                 QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                 | QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Save:
            return self.save()
        return r == QMessageBox.StandardButton.Discard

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

    def save(self) -> bool:
        if not self.path:
            return self.save_as()
        try:
            self.proj.save(self.path)
        except OSError as e:
            QMessageBox.critical(self, APP_NAME, f"保存できませんでした：\n{e}")
            return False
        self.dirty = False
        self.update_title()
        self.statusBar().showMessage("保存しました", 3000)
        return True

    def save_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(self, "名前を付けて保存",
                                              os.path.join(self._last_dir("project"), "無題.kirihari"), PROJECT_FILTER)
        if not path:
            return False
        if not path.endswith(".kirihari"):
            path += ".kirihari"
        self._remember_dir("project", path)
        self.path = path
        return self.save()

    # ---- ドラッグ＆ドロップ ----
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        clips = [f for f in files if ext(f) in VIDEO_EXT | IMAGE_EXT]
        voices = [f for f in files if ext(f) in VOICE_EXT]
        music = [f for f in files if ext(f) in AUDIO_EXT - VOICE_EXT]
        projects = [f for f in files if f.endswith(".kirihari")]
        if projects:
            self.open_project(projects[0])
            return
        if clips:
            self.add_clips(clips)
        if voices:
            self.add_voices(voices)
        if music:
            self.choose_bgm(music[0])

    def closeEvent(self, e):
        if not self.maybe_save():
            e.ignore()
            return
        if self.proc:
            self.proc.kill()
        self.player.stop()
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
        if args[0].endswith(".kirihari"):
            w.open_project(args[0])
        else:
            clips = [a for a in args if ext(a) in VIDEO_EXT | IMAGE_EXT]
            if clips:
                w.add_clips(clips)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
