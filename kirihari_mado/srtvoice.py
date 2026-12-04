"""字幕ファイル（.srt）を、ずんだもんたちの声にする（Claude に送らなくても、すぐナレーション付きに）"""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout)


class SrtVoiceDialog(QDialog):
    """字幕をどう入れるか（テロップだけ／声にする）と、話す人を決める"""

    def __init__(self, parent, names, n_lines, styles, casts):
        super().__init__(parent)
        self.setWindowTitle("字幕ファイルを入れる — きりはり窓")
        self.resize(560, 300)
        self.choice = None
        l = QVBoxLayout(self)
        lab = QLabel(f"字幕ファイルがあります（{n_lines} 個の字幕）。\n\n" + names)
        lab.setWordWrap(True)
        l.addWidget(lab)
        f = QFormLayout()
        # 話す人：今のキャラ（声が決まっている）→ VOICEVOX の声
        self.opts = []
        for c in casts:
            if c.style_id >= 0:
                self.opts.append((f"{c.name}（{c.style_label or '声'}）", c.name, c.style_id, c.style_label))
        for label, sid, cname, sname in styles:
            if not any(o[2] == sid for o in self.opts):
                self.opts.append((label, cname, sid, label))
        self.who1 = QComboBox()
        self.who2 = QComboBox()
        for o in self.opts:
            self.who1.addItem(o[0])
            self.who2.addItem(o[0])
        if len(self.opts) > 1:
            self.who2.setCurrentIndex(1)
        # はじめは、ずんだもん と めたん（それぞれ最初に見つかった声）
        z = next((i for i, o in enumerate(self.opts) if o[1].startswith("ずんだもん")), None)
        m = next((i for i, o in enumerate(self.opts) if o[1] in ("めたん", "四国めたん")), None)
        if z is not None:
            self.who1.setCurrentIndex(z)
        if m is not None:
            self.who2.setCurrentIndex(m)
        self.alt = QCheckBox("2 人で交互に読む")
        self.alt.setChecked(True)
        self.alt.toggled.connect(self.who2.setEnabled)
        f.addRow("読む人", self.who1)
        f.addRow("", self.alt)
        f.addRow("もう 1 人", self.who2)
        self.keep_tel = QCheckBox("「テロップ」の字幕ファイル（見出し）は、テロップとして入れる")
        self.keep_tel.setChecked(True)
        f.addRow("", self.keep_tel)
        l.addLayout(f)
        note = QLabel("声が字幕の時間より長いときは、自動で少し速く読みます。"
                      if styles else "⚠ VOICEVOX につながっていないので、声にはできません（テロップとしてなら入れられます）。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9aa0a8;")
        l.addWidget(note)
        row = QHBoxLayout()
        row.addStretch()
        b_cancel = QPushButton("やめる")
        b_cancel.clicked.connect(lambda *_: self.reject())
        b_tel = QPushButton("💬 テロップとして入れる")
        b_tel.clicked.connect(lambda *_: self._pick("telop"))
        b_voice = QPushButton("🗣 声にする（VOICEVOX）")
        b_voice.setDefault(True)
        b_voice.setEnabled(bool(self.opts))
        b_voice.clicked.connect(lambda *_: self._pick("voice"))
        for b in (b_cancel, b_tel, b_voice):
            row.addWidget(b)
        l.addLayout(row)
        for w in (self.who1, self.who2, self.alt):
            w.setEnabled(bool(self.opts))

    def _pick(self, c):
        self.choice = c
        self.accept()

    def speakers(self):
        """読む人のリスト [(キャラ名, スタイルID, スタイル名)]"""
        out = []
        for cb in ([self.who1, self.who2] if self.alt.isChecked() else [self.who1]):
            o = self.opts[cb.currentIndex()]
            name = o[1]
            if name == "四国めたん":
                name = "めたん"
            out.append((name, o[2], o[3]))
        return out
