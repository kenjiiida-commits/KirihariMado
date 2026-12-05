"""おまかせ編集：台本と素材から自動で組み立てる／画面録画の自動ズーム／ショート動画"""
from __future__ import annotations

import copy
import os
import subprocess

import numpy as np
from PySide6.QtCore import QSettings, Qt, QThread
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton, QVBoxLayout)

from .busy import run as busy_run
from .analysis import detect_args, keep_segments, parse_detect
from .media import IMAGE_EXT, VIDEO_EXT, ext, fmt_time, probe
from .model import Clip, Overlay, Project, Telop

GW, GH, GFPS = 96, 54, 4      # 動きを調べるときの小さな画面とコマ数


# ---------------------------------------------------------------------
# 画面録画：止まった所・動いた所
# ---------------------------------------------------------------------
def freeze_keep(path, in_s, length, min_dur=1.0, pad=0.2):
    """画面が止まっている所を除いた「残す区間」（in_s からの相対秒）"""
    try:
        r = busy_run(detect_args(path, in_s, length, "freeze", -35, min_dur), capture_output=True,
                           text=True, timeout=1800)
        cuts = parse_detect(r.stderr, "freeze", length, min_dur)
    except Exception:
        cuts = []
    keep = keep_segments(cuts, length, pad)
    return keep or [(0.0, length)]


def zoom_x(c, z):
    """画面の中心 c（0〜1）を真ん中に映すための、ズームの位置の値"""
    if z <= 1.001:
        return 0.5
    return float(min(1.0, max(0.0, (c - 1 / (2 * z)) / (1 - 1 / z))))


def motion_regions(path, in_s, length, max_area=0.22):
    """画面の一部だけが動いている所 → [(開始, 終了, x, y, 倍率)]（in_s からの相対秒）"""
    try:
        raw = busy_run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{in_s:.3f}", "-t", f"{length:.3f}",
                              "-i", path, "-an", "-vf", f"fps={GFPS},scale={GW}:{GH}:flags=area,format=gray",
                              "-f", "rawvideo", "-"], capture_output=True, timeout=1800).stdout
    except Exception:
        return []
    n = len(raw) // (GW * GH)
    if n < 3:
        return []
    f = np.frombuffer(raw[:n * GW * GH], np.uint8).reshape(n, GH, GW).astype(np.int16)
    boxes = []
    for i in range(1, n):
        m = np.abs(f[i] - f[i - 1]) > 22
        if m.sum() < 4:
            boxes.append(None)
            continue
        ys, xs = np.nonzero(m)
        boxes.append((xs.min(), xs.max() + 1, ys.min(), ys.max() + 1))
    segs = []
    cur = None          # [開始コマ, 最後に動いたコマ, x0, x1, y0, y1]
    for i, b in enumerate(boxes):
        if b is None:
            if cur and i - cur[1] > GFPS * 1.0:
                segs.append(cur)
                cur = None
            continue
        if cur is None:
            cur = [i, i, *b]
            continue
        u = (min(cur[2], b[0]), max(cur[3], b[1]), min(cur[4], b[2]), max(cur[5], b[3]))
        if (u[1] - u[0]) * (u[3] - u[2]) / (GW * GH) <= max_area:
            cur = [cur[0], i, *u]
        else:
            segs.append(cur)
            cur = [i, i, *b]
    if cur:
        segs.append(cur)
    out = []
    for s0, s1, x0, x1, y0, y1 in segs:
        dur = (s1 - s0 + 1) / GFPS
        if dur < 1.2:
            continue
        mx, my = GW * 0.06, GH * 0.06
        w = (x1 - x0 + 2 * mx) / GW
        h = (y1 - y0 + 2 * my) / GH
        z = float(min(2.2, max(1.3, min(0.85 / w, 0.85 / h))))
        cx, cy = (x0 + x1) / 2 / GW, (y0 + y1) / 2 / GH
        st = max(0.0, s0 / GFPS - 0.3)
        en = min(length, (s1 + 1) / GFPS + 0.6)
        if out and st < out[-1][1] + 0.5:
            continue
        out.append((st, en, zoom_x(cx, z), zoom_x(cy, z), round(z, 2)))
    return out


def last_frame(path, t, out_png):
    r = busy_run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-ss", f"{max(0.0, t):.3f}", "-i", path,
                        "-frames:v", "1", out_png], capture_output=True)
    return r.returncode == 0 and os.path.exists(out_png)


# ---------------------------------------------------------------------
# 声に合わせて映像を並べる
# ---------------------------------------------------------------------
def sections(proj, n_materials):
    """映像を割り当てる区切り [(開始, 終了)]。見出し（チャプター）ごと。無ければ声を素材の数で分ける"""
    end = max([v.end for v in proj.voices] + [t.end for t in proj.telops] + [0.0]) + 0.6
    if proj.chapters:
        ts = sorted({0.0} | {c.t for c in proj.chapters if c.t < end - 0.5})
    elif proj.voices and n_materials > 1:
        vs = sorted(proj.voices, key=lambda v: v.start)
        k = min(n_materials, len(vs))
        ts = [0.0] + [vs[round(i * len(vs) / k)].start for i in range(1, k)]
    else:
        ts = [0.0]
    ts = sorted(set(ts))
    return [(ts[i], ts[i + 1] if i + 1 < len(ts) else end) for i in range(len(ts))]


def build_clips(proj, materials, cut_freeze, auto_zoom, workdir, progress=lambda s: None):
    """素材から映像トラックとズームを作る → (clips, zoom_overlays)"""
    secs = sections(proj, len(materials))
    clips, zooms = [], []
    cursor = {}         # 同じ録画を続けて使うときの続きの位置
    keeps = {}
    t_line = 0.0
    for k, (a, b) in enumerate(secs):
        L = max(0.3, b - a)
        path = materials[k % len(materials)]
        progress(f"映像を並べています（{k + 1} / {len(secs)}）：{os.path.basename(path)}")
        if ext(path) in IMAGE_EXT:
            clips.append(Clip(path, kind="image", in_s=0, out_s=round(L, 3)))
            t_line += L
            continue
        info = probe(path)
        dur = info["duration"]
        if dur <= 0:
            continue
        if path not in keeps:
            keeps[path] = freeze_keep(path, 0.0, dur) if cut_freeze else [(0.0, dur)]
        pos = cursor.get(path, 0.0)
        need = L
        last_src = pos
        for s, e in keeps[path]:
            if need <= 0.05:
                break
            if e <= pos:
                continue
            s = max(s, pos)
            take = min(e - s, need)
            if take < 0.1:
                continue
            c = Clip(path, kind="video", in_s=round(s, 3), out_s=round(s + take, 3), src_duration=dur,
                     has_audio=info["has_audio"], volume=0.0 if proj.voices else 1.0)
            clips.append(c)
            if auto_zoom:
                for zs, ze, zx, zy, z in motion_regions(path, s, take):
                    zooms.append(Overlay(kind="zoom", start=round(t_line + zs, 2), end=round(t_line + ze, 2),
                                         x=zx, y=zy, zoom=z, auto=True))
            t_line += take
            need -= take
            last_src = s + take
        cursor[path] = last_src
        if need > 0.05:   # 録画が足りない分は最後の絵で止めておく
            png = os.path.join(workdir, f"hold_{len(clips):03d}.png")
            if last_frame(path, max(0.0, last_src - 0.1), png):
                clips.append(Clip(png, kind="image", in_s=0, out_s=round(need, 3)))
                t_line += need
    return clips, zooms, secs


# ---------------------------------------------------------------------
# ショート動画：一部を切り出して縦長に
# ---------------------------------------------------------------------
def slice_project(proj, a, b):
    q = Project.from_dict(proj.to_dict())
    kept_voices = [v for v in q.voices if a - 0.05 <= v.start < b]
    if kept_voices:
        b = max(b, max(v.end for v in kept_voices))
    clips = []
    acc = 0.0
    for c in q.clips:
        cs, ce = acc, acc + c.length
        acc = ce
        s, e = max(a, cs), min(b, ce)
        if e - s < 0.05:
            continue
        n = copy.deepcopy(c)
        if c.kind == "image":
            n.in_s, n.out_s = 0.0, e - s
        else:
            n.in_s, n.out_s = c.in_s + (s - cs), c.in_s + (e - cs)
        clips.append(n)
    q.clips = clips
    for v in kept_voices:
        v.start -= a
    q.voices = kept_voices
    uids = {v.uid for v in kept_voices}
    tel = []
    for t in q.telops:
        if t.voice_uid and t.voice_uid not in uids:
            continue
        if t.end > a and t.start < b:
            t.start, t.end = max(0.0, t.start - a), min(b, t.end) - a
            tel.append(t)
    q.telops = tel
    ovs = []
    for o in q.overlays:
        if o.kind == "sound" and not (a <= o.start < b):
            continue
        if o.end > a and o.start < b:
            o.start, o.end = max(0.0, o.start - a), min(b, o.end) - a
            ovs.append(o)
    q.overlays = ovs
    q.chapters = []
    return q, b - a


# ---------------------------------------------------------------------
# おまかせ編集の画面
# ---------------------------------------------------------------------
class AutoDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.settings = QSettings("kirihari-mado", "kirihari-mado")
        self.setWindowTitle("🪄 おまかせ編集")
        self.resize(1000, 700)
        P = win.proj
        lay = QHBoxLayout(self)

        g1 = QGroupBox("① 台本")
        l1 = QVBoxLayout(g1)
        l1.addWidget(self._note("「名前：セリフ」で 1 行ずつ。「# 見出し」ごとに映像が切り替わります。"))
        self.edit = QPlainTextEdit(P.script or "")
        from .voicevox import SAMPLE
        self.edit.setPlaceholderText(SAMPLE)
        l1.addWidget(self.edit, 1)
        self.use_existing = QCheckBox("台本から声を作らず、今ある声をそのまま使う")
        self.use_existing.setEnabled(bool(P.voices))
        self.use_existing.toggled.connect(lambda on: self.edit.setEnabled(not on))
        l1.addWidget(self.use_existing)
        lay.addWidget(g1, 1)

        right = QVBoxLayout()
        g2 = QGroupBox("② 映像の素材（上から順番に使います）")
        l2 = QVBoxLayout(g2)
        self.mats = QListWidget()
        for c in P.clips:      # 今ある素材を最初に入れておく
            if c.path not in self._paths() and "hold_" not in os.path.basename(c.path):
                self.mats.addItem(c.path)
        l2.addWidget(self.mats, 1)
        row = QHBoxLayout()
        for text, slot in (("追加", self.add_mat), ("外す", self.del_mat), ("↑", lambda: self.move(-1)),
                           ("↓", lambda: self.move(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        l2.addLayout(row)
        l2.addWidget(self._note("背景の画像や画面録画など。見出しが素材より多いときは、もう一度上から使います。"))
        right.addWidget(g2, 1)

        g3 = QGroupBox("③ 仕上げ")
        l3 = QVBoxLayout(g3)
        self.cut_freeze = QCheckBox("画面録画の、画面が止まっている所を切る")
        self.zoom = QCheckBox("画面録画の、動いている所を自動でズーム")
        self.se = QCheckBox("見出しが変わる所に効果音（シュッ）")
        for c in (self.cut_freeze, self.zoom, self.se):
            c.setChecked(True)
            l3.addWidget(c)
        br = QHBoxLayout()
        self.bgm_label = QLabel(os.path.basename(P.bgm.path) if P.bgm.path else "BGM なし")
        self.bgm_path = P.bgm.path
        b = QPushButton("♪ BGM を選ぶ")
        b.clicked.connect(self.pick_bgm)
        br.addWidget(self.bgm_label, 1)
        br.addWidget(b)
        l3.addLayout(br)
        right.addWidget(g3)
        right.addWidget(self._note("今のタイムラインの映像・声・テロップは作り直されます（Ctrl+Z で元に戻せます）。"
                                   "立ち絵は「🧍 キャラ」で決めたものを使います。"))
        go = QPushButton("🪄 おまかせで作る")
        go.setStyleSheet("QPushButton{background:#e8890c; color:white; font-weight:bold; padding:12px;"
                         " border-radius:4px; font-size:12pt;}")
        go.clicked.connect(self.start)
        right.addWidget(go)
        lay.addLayout(right, 1)
        self.params = None

    @staticmethod
    def _note(t):
        l = QLabel(t)
        l.setWordWrap(True)
        l.setStyleSheet("color:#888;")
        return l

    def _paths(self):
        return [self.mats.item(i).text() for i in range(self.mats.count())]

    def add_mat(self):
        flt = "動画・画像 (" + " ".join("*" + e for e in sorted(VIDEO_EXT | IMAGE_EXT)) + ")"
        files, _ = QFileDialog.getOpenFileNames(self, "映像の素材を選ぶ", self.win._last_dir("clip"), flt)
        for f in files:
            self.mats.addItem(f)
        if files:
            self.win._remember_dir("clip", files[0])

    def del_mat(self):
        r = self.mats.currentRow()
        if r >= 0:
            self.mats.takeItem(r)

    def move(self, d):
        r = self.mats.currentRow()
        j = r + d
        if 0 <= r < self.mats.count() and 0 <= j < self.mats.count():
            it = self.mats.takeItem(r)
            self.mats.insertItem(j, it)
            self.mats.setCurrentRow(j)

    def pick_bgm(self):
        from .bgmlib import BgmLibraryDialog
        d = BgmLibraryDialog(self.win)
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        path = d.chosen["path"] if d.chosen else d.picked_file
        if path:
            self.bgm_path = path
            self.bgm_label.setText(d.chosen["title"] if d.chosen else os.path.basename(path))

    def start(self):
        mats = self._paths()
        if not mats:
            QMessageBox.information(self, "おまかせ編集", "② に映像の素材（背景の画像や画面録画）を 1 つ以上入れてください。")
            return
        self.params = dict(materials=mats, cut_freeze=self.cut_freeze.isChecked(), zoom=self.zoom.isChecked(),
                           se=self.se.isChecked(), bgm=self.bgm_path)
        if self.use_existing.isChecked():
            self.params["synth"] = None
            self.accept()
            return
        from .voicevox import SynthWorker, line_style_id, names_in, parse_script, speakers
        text = self.edit.toPlainText()
        default = self.win.proj.casts[0].name if self.win.proj.casts else "ずんだもん"
        items = parse_script(text, default)
        if not [i for i in items if i[0] == "line"]:
            QMessageBox.information(self, "おまかせ編集", "① に台本を書いてください。")
            return
        try:
            styles = speakers()
        except Exception:
            QMessageBox.warning(self, "おまかせ編集", "VOICEVOX につながりません。\nVOICEVOX を起動してから、もう一度押してください。")
            return
        sid = {}
        for name in names_in(items):
            c = self.win.proj.cast_by_name(name)
            if c is not None and c.style_id >= 0:
                sid[name] = c.style_id
                continue
            cands = [s for s in styles if s[2] == name] or [s for s in styles if name in s[2] or s[2] in name]
            normal = [s for s in cands if s[3] == "ノーマル"]
            sid[name] = (normal or cands or styles)[0][1]
        labels = {s[1]: s[0] for s in styles}
        jobs = [(i, it[1], it[2], line_style_id(styles, sid[it[1]], it)) for i, it in enumerate(items) if it[0] == "line"]
        self._items, self._sid, self._labels, self._text = items, sid, labels, text
        self._prog = QProgressDialog("声を作っています…", "中止", 0, len(jobs), self)
        self._prog.setWindowTitle("おまかせ編集")
        self._prog.setWindowModality(Qt.WindowModality.WindowModal)
        self._prog.setMinimumDuration(0)
        self.thread = QThread(self)
        self.worker = SynthWorker(jobs, self.win.voice_dir(), float(self.settings.value("script/speed", 1.1)))
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self._on_prog)
        self.worker.finished.connect(self._on_done)
        self._prog.canceled.connect(lambda: setattr(self.worker, "stop", True))
        self.thread.start()

    def _on_prog(self, n, total, label):
        self._prog.setLabelText(f"声を作っています…（{n + 1} / {total}）\n{label}")
        self._prog.setValue(n)

    def _on_done(self, done, err):
        self.thread.quit()
        self.thread.wait()
        self._prog.reset()
        if err and not done:
            QMessageBox.warning(self, "おまかせ編集", err)
            return
        self.params["synth"] = dict(items=self._items, done=done,
                                    styles={n: (s, self._labels.get(s, "")) for n, s in self._sid.items()},
                                    gap=float(self.settings.value("script/gap", 0.3)),
                                    blank=float(self.settings.value("script/blank", 0.8)),
                                    at_playhead=False, telop=True, chapters=True, script=self._text, error=err)
        self.accept()


# ---------------------------------------------------------------------
# ショート動画の画面
# ---------------------------------------------------------------------
class ShortsDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        P = win.proj
        self.setWindowTitle("📱 ショート動画を作る")
        self.resize(560, 0)
        lay = QVBoxLayout(self)
        lay.addWidget(AutoDialog._note("作った動画の一部を切り出して、縦長（1080×1920）のショート動画にします。"
                                       "見出し（チャプター）を選ぶと、そのまとまりを使います。"))
        f = QFormLayout()
        self.range = QComboBox()
        total = P.total_length()
        chs = sorted(P.chapters, key=lambda c: c.t)
        for i, c in enumerate(chs):
            e = chs[i + 1].t if i + 1 < len(chs) else total
            self.range.addItem(f"🔖 {c.title}（{fmt_time(c.t)[:-3]}〜、{e - c.t:.0f} 秒）", (c.t, e, c.title))
        self.range.addItem(f"最初から（{min(60, total):.0f} 秒）", (0.0, total, ""))
        t0 = win.engine.t
        self.range.addItem(f"赤い線の所から（{fmt_time(t0)[:-3]}〜）", (t0, total, ""))
        self.maxlen = QDoubleSpinBox()
        self.maxlen.setRange(10, 180)
        self.maxlen.setValue(60)
        self.maxlen.setSuffix(" 秒まで")
        self.title = QLineEdit()
        self.title.setPlaceholderText("上に大きく出す文字（空なら出しません）")
        self.range.currentIndexChanged.connect(self._title)
        f.addRow("使う所", self.range)
        f.addRow("長さ", self.maxlen)
        f.addRow("上の文字", self.title)
        lay.addLayout(f)
        lay.addWidget(AutoDialog._note("YouTube ショートは 3 分まで投稿できますが、短い方が見てもらいやすいです。"
                                       "セリフの途中で切れないよう、終わりは声の切れ目に合わせます。"))
        go = QPushButton("📱 ショート動画を書き出す")
        go.setStyleSheet("QPushButton{background:#2b7de9; color:white; font-weight:bold; padding:10px; border-radius:4px;}")
        go.clicked.connect(self.make)
        lay.addWidget(go)
        self._title()

    def _title(self):
        a, b, title = self.range.currentData()
        base = os.path.splitext(os.path.basename(self.win.path))[0] if self.win.path else ""
        self.title.setText(title or base)

    def make(self):
        P = self.win.proj
        a, b, _ = self.range.currentData()
        b = min(b, a + self.maxlen.value())
        # 終わりを声の切れ目に合わせる
        ends = [v.end for v in P.voices if a < v.end <= b + 0.01]
        if ends:
            b = min(b, max(ends) + 0.4)
        q, L = slice_project(P, a, b)
        if L > 180:
            q, L = slice_project(P, a, a + 179)
        q.width, q.height = 1080, 1920
        for c in q.casts:
            c.size = min(0.35, c.size * 0.6)
        q.overlays = [o for o in q.overlays if o.kind != "zoom"]   # 縦長では黒い帯ごと拡大してしまうので外す
        if self.title.text().strip():
            q.telops.append(Telop(text=self.title.text().strip(), start=0, end=L, position="top", size=96,
                                  color="#ffe600", outline="#000000"))
        base = os.path.splitext(os.path.basename(self.win.path))[0] if self.win.path else "動画"
        self.accept()
        self.win.export(proj=q, name=base + "_ショート")
