"""台本から VOICEVOX で声を作る（VOICEVOX を起動しておくだけで使える）"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
import wave

from PySide6.QtCore import QObject, QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QGridLayout,
                               QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressDialog,
                               QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget)

BASE = "http://127.0.0.1:50021"

SAMPLE = """# はじめに
ずんだもん：こんにちは、ずんだもんなのだ！
めたん：四国めたんよ。今日はUbuntuの話をするわ。

# 動画編集ソフト
ずんだもん：きりはり窓を使えば、動画づくりもかんたんなのだ。
名前を書かない行は、ひとつ前と同じ人が話すのだ。"""


# ---------------------------------------------------------------------
# VOICEVOX とのやりとり
# ---------------------------------------------------------------------
# 自分のパソコンの VOICEVOX につなぐので、プロキシは通さない
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get(path, timeout=3):
    with _OPENER.open(BASE + path, timeout=timeout) as r:
        return r.read()


def _post(path, body=b"", timeout=60):
    req = urllib.request.Request(BASE + path, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with _OPENER.open(req, timeout=timeout) as r:
        return r.read()


def speakers():
    """[(表示名, スタイルID, キャラ名, スタイル名)]。つながらなければ例外"""
    data = json.loads(_get("/speakers"))
    out = []
    for sp in data:
        for st in sp.get("styles", []):
            out.append((f"{sp['name']}（{st['name']}）", int(st["id"]), sp["name"], st["name"]))
    return out


def synthesize(text, style_id, speed=1.0, pitch=0.0, intonation=1.0):
    from .yomi import apply as yomi_apply
    text = yomi_apply(text)      # 読み方の辞書で直してから読む
    q = json.loads(_post(f"/audio_query?text={urllib.parse.quote(text)}&speaker={style_id}"))
    q["speedScale"] = speed
    q["pitchScale"] = pitch
    q["intonationScale"] = intonation
    q["prePhonemeLength"] = 0.08
    q["postPhonemeLength"] = 0.08
    return _post(f"/synthesis?speaker={style_id}", json.dumps(q).encode("utf-8"), timeout=120)


def wav_length(path):
    try:
        with wave.open(path) as w:
            return w.getnframes() / float(w.getframerate())
    except (wave.Error, OSError, EOFError):
        return 0.0


# ---------------------------------------------------------------------
# 台本の読み取り
# ---------------------------------------------------------------------
_NAME_RE = re.compile(r"^\s*([^\s:：「」]{1,24})\s*[:：]\s*(.+)$")


def parse_script(text, default_name):
    """[("line", 名前, セリフ, 前の空行の数, 表情) / ("chapter", 見出し)]
    「ずんだもん（おどろき）：」と書くと、名前は「ずんだもん」、表情は「おどろき」"""
    from .looks import split_face
    items = []
    cur = default_name
    face = ""
    blank = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            blank += 1
            continue
        if line.startswith("#") or line.startswith("＃"):
            title = line.lstrip("#＃ 　").strip()
            if title:
                items.append(("chapter", title))
            continue
        m = _NAME_RE.match(line)
        if m:
            cur, line = m.group(1), m.group(2).strip()
            cur, face = split_face(cur)
        line = line.strip("「」 ")
        if line:
            items.append(("line", cur, line, blank, face))
        blank = 0
    return items


def line_style_id(styles, sid, item):
    """表情が VOICEVOX の声の種類（ささやき・なみだめ など）なら、その種類の声で読む"""
    from .looks import face_style
    face = item[4] if len(item) > 4 else ""
    return face_style(styles, sid, face) or sid


def names_in(items):
    out = []
    for it in items:
        if it[0] == "line" and it[1] not in out:
            out.append(it[1])
    return out


def safe_name(s, n=20):
    s = re.sub(r'[\\/:*?"<>|\n\r\t]', "", s)
    return s[:n]


# ---------------------------------------------------------------------
# 裏で声を作る
# ---------------------------------------------------------------------
class SynthWorker(QObject):
    progress = Signal(int, int, str)
    finished = Signal(list, str)     # [(index, path, length)], エラー文（空なら成功）

    def __init__(self, jobs, outdir, speed):
        super().__init__()
        self.jobs = jobs          # [(index, name, text, style_id)]
        self.outdir = outdir
        self.speed = speed
        self.stop = False

    def run(self):
        done = []
        os.makedirs(self.outdir, exist_ok=True)
        stamp = time.strftime("%H%M%S")
        for n, (i, name, text, sid) in enumerate(self.jobs):
            if self.stop:
                self.finished.emit(done, "中止しました")
                return
            self.progress.emit(n, len(self.jobs), f"{name}：{text[:24]}")
            try:
                wav = synthesize(text, sid, self.speed)
            except Exception as e:  # noqa
                self.finished.emit(done, f"声を作れませんでした（{n + 1} 行目）：{e}")
                return
            path = os.path.join(self.outdir, f"{stamp}_{n + 1:03d}_{safe_name(name, 10)}_{safe_name(text)}.wav")
            with open(path, "wb") as f:
                f.write(wav)
            with open(os.path.splitext(path)[0] + ".txt", "w", encoding="utf-8") as f:
                f.write(text)
            done.append((i, path, wav_length(path)))
        self.finished.emit(done, "")


# ---------------------------------------------------------------------
# 台本の画面
# ---------------------------------------------------------------------
class ScriptDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.settings = QSettings("kirihari-mado", "kirihari-mado")
        self.setWindowTitle("台本から声を作る（VOICEVOX）")
        self.resize(1100, 700)
        self.styles = []          # speakers() の結果
        self.rows = {}            # 名前 -> QComboBox
        self.result = None

        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText(SAMPLE)
        self.edit.setPlainText(win.proj.script or "")
        f = self.edit.font()
        f.setPointSizeF(f.pointSizeF() + 1.5)
        self.edit.setFont(f)
        help_ = QLabel("書き方：「名前：セリフ」で 1 行ずつ。名前を書かない行は前と同じ人。"
                       "空いた行は少し長い間（ま）になります。「# 見出し」はチャプターになります。")
        help_.setWordWrap(True)
        help_.setStyleSheet("color:#888;")
        sample = QPushButton("書き方の見本を入れる")
        sample.clicked.connect(lambda: self.edit.setPlainText(SAMPLE))
        left = QVBoxLayout()
        left.addWidget(help_)
        left.addWidget(self.edit, 1)
        left.addWidget(sample, alignment=Qt.AlignmentFlag.AlignLeft)

        # 右側
        right = QVBoxLayout()
        g0 = QGroupBox("VOICEVOX")
        g0l = QHBoxLayout(g0)
        self.status = QLabel()
        self.status.setWordWrap(True)
        rc = QPushButton("🔄 つなぐ")
        rc.clicked.connect(self.connect_engine)
        g0l.addWidget(self.status, 1)
        g0l.addWidget(rc)
        right.addWidget(g0)
        yb = QPushButton("📖 読み方の辞書（読み間違いを直す）")
        yb.clicked.connect(lambda *_: self.open_yomi())
        right.addWidget(yb)

        g1 = QGroupBox("話す人と声")
        self.cast_box = QGridLayout(g1)
        right.addWidget(g1)

        g2 = QGroupBox("設定")
        f2 = QFormLayout(g2)
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.5, 2.0)
        self.speed.setSingleStep(0.05)
        self.speed.setValue(float(self.settings.value("script/speed", 1.1)))
        self.gap = QDoubleSpinBox()
        self.gap.setRange(0.0, 3.0)
        self.gap.setSingleStep(0.1)
        self.gap.setSuffix(" 秒")
        self.gap.setValue(float(self.settings.value("script/gap", 0.3)))
        self.blank_gap = QDoubleSpinBox()
        self.blank_gap.setRange(0.0, 5.0)
        self.blank_gap.setSingleStep(0.1)
        self.blank_gap.setSuffix(" 秒")
        self.blank_gap.setValue(float(self.settings.value("script/blank", 0.8)))
        self.where = QComboBox()
        self.where.addItems(["今ある声の後ろに続ける", "赤い線（再生位置）から"])
        self.mk_telop = QCheckBox("テロップも作る")
        self.mk_telop.setChecked(True)
        self.mk_chap = QCheckBox("「# 見出し」からチャプターを作る")
        self.mk_chap.setChecked(True)
        f2.addRow("話す速さ", self.speed)
        f2.addRow("セリフのすき間", self.gap)
        f2.addRow("空いた行の間（ま）", self.blank_gap)
        f2.addRow("置く場所", self.where)
        f2.addRow("", self.mk_telop)
        f2.addRow("", self.mk_chap)
        right.addWidget(g2)
        right.addStretch()
        go = QPushButton("🎙 声を作ってならべる")
        go.setStyleSheet("QPushButton{background:#2b7de9; color:white; font-weight:bold; padding:10px;"
                         " border-radius:4px;}")
        go.clicked.connect(self.generate)
        right.addWidget(go)
        close = QPushButton("閉じる")
        close.clicked.connect(self.reject)
        right.addWidget(close)
        rw = QWidget()
        rw.setLayout(right)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(rw)
        sc.setMinimumWidth(430)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        main = QHBoxLayout(self)
        main.addLayout(left, 1)
        main.addWidget(sc)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self.update_casts)
        self.edit.textChanged.connect(self.timer.start)
        QTimer.singleShot(50, self.connect_engine)

    # ---- VOICEVOX ----
    def open_yomi(self):
        from .yomi import YomiDialog
        YomiDialog(self).exec()

    def connect_engine(self):
        try:
            self.styles = speakers()
            self.status.setText(f"✅ つながりました（声 {len(self.styles)} 種類）")
            self.status.setStyleSheet("color:#2e8b3a;")
        except Exception:
            self.styles = []
            self.status.setText("⚠ VOICEVOX につながりません。\nVOICEVOX を起動してから「つなぐ」を押してください"
                                "（起動しておくだけで OK）。")
            self.status.setStyleSheet("color:#c0392b;")
        self.rows.clear()
        self.update_casts()

    def _default_name(self):
        return self.win.proj.casts[0].name if self.win.proj.casts else "ずんだもん"

    def update_casts(self):
        items = parse_script(self.edit.toPlainText(), self._default_name())
        names = names_in(items) or [self._default_name()]
        # 作り直す
        while self.cast_box.count():
            w = self.cast_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        old = {n: cb.currentData() for n, cb in self.rows.items()}
        self.rows = {}
        for r, name in enumerate(names):
            self.cast_box.addWidget(QLabel(name), r, 0)
            cb = QComboBox()
            cb.setMinimumWidth(240)
            for label, sid, spname, stname in self.styles:
                cb.addItem(label, sid)
            want = old.get(name)
            cast = self.win.proj.cast_by_name(name)
            if want is None and cast is not None and cast.style_id >= 0:
                want = cast.style_id
            if want is None:
                want = self._guess(name)
            k = cb.findData(want) if want is not None else -1
            if k >= 0:
                cb.setCurrentIndex(k)
            cb.setEnabled(bool(self.styles))
            self.cast_box.addWidget(cb, r, 1)
            self.rows[name] = cb

    def _guess(self, name):
        """名前から声を推測（「ずんだもん」→ ずんだもん（ノーマル））"""
        cands = [s for s in self.styles if s[2] == name] or [s for s in self.styles if name in s[2] or s[2] in name]
        if not cands:
            return self.styles[0][1] if self.styles else None
        normal = [s for s in cands if s[3] == "ノーマル"]
        return (normal or cands)[0][1]

    # ---- 作る ----
    def generate(self):
        text = self.edit.toPlainText()
        items = parse_script(text, self._default_name())
        lines = [it for it in items if it[0] == "line"]
        if not lines:
            QMessageBox.information(self, "台本", "台本が空です。左に「名前：セリフ」の形で書いてください。")
            return
        if not self.styles:
            QMessageBox.warning(self, "台本", "VOICEVOX につながっていません。\nVOICEVOX を起動してから「🔄 つなぐ」を押してください。")
            return
        for k, v in (("speed", self.speed.value()), ("gap", self.gap.value()), ("blank", self.blank_gap.value())):
            self.settings.setValue(f"script/{k}", v)
        sid = {n: cb.currentData() for n, cb in self.rows.items()}
        jobs = [(i, it[1], it[2], line_style_id(self.styles, sid.get(it[1], self.styles[0][1]), it))
                for i, it in enumerate(items) if it[0] == "line"]
        outdir = self.win.voice_dir()
        prog = QProgressDialog("声を作っています…", "中止", 0, len(jobs), self)
        prog.setWindowTitle("VOICEVOX")
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        prog.setValue(0)
        self.thread = QThread(self)
        self.worker = SynthWorker(jobs, outdir, self.speed.value())
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)

        self._prog = prog
        self._gen = dict(items=items, sid=sid, text=text)
        self.worker.progress.connect(self._on_prog)       # 画面側（このダイアログ）で受け取る
        self.worker.finished.connect(self._on_done)
        prog.canceled.connect(lambda: setattr(self.worker, "stop", True))
        self.thread.start()

    def _on_prog(self, n, total, label):
        self._prog.setLabelText(f"声を作っています…（{n + 1} / {total}）\n{label}")
        self._prog.setValue(n)

    def _on_done(self, done, err):
        self.thread.quit()
        self.thread.wait()
        self._prog.reset()
        if err and not done:
            QMessageBox.warning(self, "台本", err)
            return
        g = self._gen
        labels = {sid_: lab for lab, sid_, *_ in self.styles}
        self.result = dict(items=g["items"], done=done, styles={n: (s, labels.get(s, "")) for n, s in g["sid"].items()},
                           gap=self.gap.value(), blank=self.blank_gap.value(),
                           at_playhead=self.where.currentIndex() == 1,
                           telop=self.mk_telop.isChecked(), chapters=self.mk_chap.isChecked(),
                           script=g["text"], error=err)
        self.accept()

    def reject(self):
        # 台本はプロジェクトに残しておく
        if self.edit.toPlainText() != (self.win.proj.script or ""):
            self.win.proj.script = self.edit.toPlainText()
            self.win.dirty = True
            self.win.update_title()
        super().reject()
