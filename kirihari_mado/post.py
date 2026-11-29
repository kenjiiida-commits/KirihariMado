"""投稿の準備：チャプター・概要欄（クレジット表記つき）・字幕ファイル"""
from __future__ import annotations

import os
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget)

REPO_URL = "https://github.com/kenjiiida-commits/KirihariMado"


def yt_time(t):
    t = int(t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def srt_time(t):
    ms = int(round(t * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def chapter_lines(proj):
    """YouTube のチャプター文と、注意点"""
    chs = sorted(proj.chapters, key=lambda c: c.t)
    notes = []
    lines = []
    if not chs:
        return "", ["チャプターがまだありません。タイムラインの「🔖 チャプター」か、台本の「# 見出し」で入れられます。"]
    if chs[0].t > 0.5:
        lines.append("0:00 はじめに")
        notes.append("YouTube のチャプターは 0:00 から始める決まりなので、「0:00 はじめに」を足しました。")
    for c in chs:
        lines.append(f"{yt_time(0 if c.t <= 0.5 else c.t)} {c.title}")
    if len(lines) < 3:
        notes.append("YouTube のチャプターは 3 つ以上ないと表示されません。")
    times = [0.0 if c.t <= 0.5 else c.t for c in chs]
    if chs[0].t > 0.5:
        times = [0.0] + times
    times.append(proj.total_length())
    short = [lines[i] for i in range(len(lines)) if times[i + 1] - times[i] < 10]
    if short:
        notes.append("10 秒より短いチャプターは表示されません：" + "、".join(s.split(" ", 1)[1] for s in short))
    return "\n".join(lines), notes


def voicevox_names(proj):
    """クレジットに書く VOICEVOX のキャラ名"""
    names = []
    for v in proj.voices:
        n = ""
        c = proj.cast_of_voice(v)
        if c is not None and c.style_label:
            n = c.style_label.split("（")[0]
        else:
            m = re.match(r"^\d+_([^_（(]+)", os.path.basename(v.path))
            if m:
                n = m.group(1)
            elif c is not None and c.style_id >= 0:
                n = c.name
        if n and n not in names:
            names.append(n)
    return names


def description(proj, title):
    chap, _ = chapter_lines(proj)
    parts = [title, "", "（ここに動画の説明を一言）", ""]
    if chap:
        parts += ["■ 目次", chap, ""]
    credit = [f"VOICEVOX:{n}" for n in voicevox_names(proj)]
    if proj.bgm.path:
        from .bgmlib import credit_for
        bc = proj.bgm.credit or credit_for(proj.bgm.path)
        credit.append(bc or f"BGM：{os.path.splitext(os.path.basename(proj.bgm.path))[0]}（音源の名前・URLを書いてください）")
    seen = set()
    for c in proj.casts:
        if not c.path:
            continue
        cr = (c.credit or "").strip()
        if not cr:
            cr = f"立ち絵（{c.name}）：（作者・入手先を書いてください）"
        elif not cr.startswith("立ち絵"):
            cr = f"立ち絵（{c.name}）：{cr}"
        if cr not in seen:
            seen.add(cr)
            credit.append(cr)
    if credit:
        parts += ["■ クレジット"] + credit + [""]
    parts += ["■ 使ったソフト", f"きりはり窓（Ubuntu 用の動画編集ソフト） {REPO_URL}"]
    return "\n".join(parts)


def srt_text(proj):
    out = []
    n = 0
    for t in sorted(proj.telops, key=lambda x: x.start):
        if not t.text.strip():
            continue
        n += 1
        out += [str(n), f"{srt_time(t.start)} --> {srt_time(t.end)}", t.text.strip(), ""]
    return "\n".join(out)


class PostDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("投稿の準備（YouTube）")
        self.resize(820, 640)
        P = win.proj
        title = os.path.splitext(os.path.basename(win.path))[0] if win.path else "動画のタイトル"
        tabs = QTabWidget()

        # 概要欄
        w1 = QWidget()
        l1 = QVBoxLayout(w1)
        l1.addWidget(QLabel("YouTube Studio の「説明」にそのまま貼り付けられます。（ ）の所は書きかえてください。"))
        self.desc = QPlainTextEdit(description(P, title))
        l1.addWidget(self.desc, 1)
        b1 = QPushButton("📋 コピーする")
        b1.clicked.connect(lambda: self.copy(self.desc.toPlainText(), "概要欄"))
        l1.addWidget(b1, alignment=Qt.AlignmentFlag.AlignRight)
        tabs.addTab(w1, "📝 概要欄")

        # チャプター
        w2 = QWidget()
        l2 = QVBoxLayout(w2)
        chap, notes = chapter_lines(P)
        l2.addWidget(QLabel("概要欄に入れると、YouTube の再生バーに目次（チャプター）が出ます。"))
        self.chap = QPlainTextEdit(chap)
        l2.addWidget(self.chap, 1)
        nl = QLabel("\n".join("⚠ " + n for n in notes) if notes else "✅ YouTube のチャプターの決まりを満たしています。")
        nl.setWordWrap(True)
        nl.setStyleSheet("color:#c07000;" if notes else "color:#2e8b3a;")
        l2.addWidget(nl)
        b2 = QPushButton("📋 コピーする")
        b2.clicked.connect(lambda: self.copy(self.chap.toPlainText(), "チャプター"))
        l2.addWidget(b2, alignment=Qt.AlignmentFlag.AlignRight)
        tabs.addTab(w2, "🔖 チャプター")

        # 字幕
        w3 = QWidget()
        l3 = QVBoxLayout(w3)
        l3.addWidget(QLabel("テロップから字幕ファイル（.srt）を作ります。YouTube Studio の「字幕」でアップロードすると、\n"
                            "自動翻訳や検索にも使われます。"))
        self.srt = QPlainTextEdit(srt_text(P))
        self.srt.setReadOnly(True)
        l3.addWidget(self.srt, 1)
        b3 = QPushButton("💾 字幕ファイルを保存（.srt）")
        b3.clicked.connect(self.save_srt)
        l3.addWidget(b3, alignment=Qt.AlignmentFlag.AlignRight)
        tabs.addTab(w3, "💬 字幕ファイル")

        lay = QVBoxLayout(self)
        lay.addWidget(tabs, 1)
        close = QPushButton("閉じる")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(close)
        lay.addLayout(row)

    def copy(self, text, what):
        QApplication.clipboard().setText(text)
        QMessageBox.information(self, "投稿の準備", f"{what}をコピーしました。YouTube Studio に貼り付けてください。")

    def save_srt(self):
        text = self.srt.toPlainText()
        if not text.strip():
            QMessageBox.information(self, "投稿の準備", "テロップがないので、字幕ファイルは作れません。")
            return
        base = os.path.splitext(os.path.basename(self.win.path))[0] if self.win.path else "動画"
        start = self.win.settings.value("dir/export", os.path.expanduser("~"))
        out, _ = QFileDialog.getSaveFileName(self, "字幕ファイルの保存先", os.path.join(start, base + ".srt"),
                                             "字幕ファイル (*.srt)")
        if not out:
            return
        if not out.lower().endswith(".srt"):
            out += ".srt"
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
        QMessageBox.information(self, "投稿の準備", f"保存しました。\n{out}")
