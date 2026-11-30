"""読み方の辞書：ずんだもんたちが読み間違える言葉を、正しい読みに直してから VOICEVOX に渡す

テロップには元の書き方（Ubuntu など）のまま出て、声だけ「ウブントゥ」と読む。
"""
from __future__ import annotations

import json
import os
import re
import tempfile

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

DICT_PATH = os.path.join(os.path.expanduser("~"), ".local", "share", "kirihari-mado", "yomi.json")

# はじめから入れておく言葉（あとから消したり直したりできる）
DEFAULT_WORDS = [
    ["Ubuntu", "ウブントゥ"],
    ["Linux", "リナックス"],
    ["GitHub", "ギットハブ"],
    ["VOICEVOX", "ボイスボックス"],
    ["YouTube", "ユーチューブ"],
    ["Windows", "ウィンドウズ"],
    ["Mitaka", "ミタカ"],
    ["GNOME", "ノーム"],
    ["Snap", "スナップ"],
    ["Flatpak", "フラットパック"],
    ["概要欄", "がいようらん"],
]

_cache = {"mtime": None, "words": None}


def load_words():
    """[[書き方, 読み], ...]"""
    try:
        mt = os.path.getmtime(DICT_PATH)
    except OSError:
        return [list(w) for w in DEFAULT_WORDS]
    if _cache["mtime"] == mt and _cache["words"] is not None:
        return [list(w) for w in _cache["words"]]
    try:
        with open(DICT_PATH, encoding="utf-8") as f:
            data = json.load(f)
        words = [[str(a), str(b)] for a, b in data.get("words", []) if str(a).strip() and str(b).strip()]
    except (OSError, ValueError, TypeError):
        words = [list(w) for w in DEFAULT_WORDS]
    _cache.update(mtime=mt, words=words)
    return [list(w) for w in words]


def save_words(words):
    os.makedirs(os.path.dirname(DICT_PATH), exist_ok=True)
    tmp = DICT_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"words": words}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, DICT_PATH)
    _cache.update(mtime=None, words=None)


def apply(text, words=None):
    """セリフの中の言葉を、辞書の読みに置きかえる（長い言葉から先に。英字は大文字小文字を区別しない）"""
    words = load_words() if words is None else words
    for src, yomi in sorted(words, key=lambda w: -len(w[0])):
        if not src:
            continue
        if re.fullmatch(r"[A-Za-z0-9 .+\-_]+", src):
            # 英字の言葉は、ほかの英単語の一部とまちがえないように区切りを見る
            pat = r"(?<![A-Za-z])" + re.escape(src) + r"(?![A-Za-z])"
            text = re.sub(pat, yomi, text, flags=re.IGNORECASE)
        else:
            text = text.replace(src, yomi)
    return text


class YomiDialog(QDialog):
    """辞書を見る・足す・直す"""

    def __init__(self, parent=None, style_id=None):
        super().__init__(parent)
        self.setWindowTitle("📖 読み方の辞書 — きりはり窓")
        self.resize(560, 560)
        self.style_id = style_id
        self.player = None
        l = QVBoxLayout(self)
        note = QLabel("ずんだもんたちが読み間違える言葉を登録すると、声を作るときに正しく読みます。"
                      "テロップの文字はそのままです。<br>"
                      "読みは<b>カタカナかひらがな</b>で書いてください。")
        note.setWordWrap(True)
        l.addWidget(note)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["書き方（テロップの文字）", "読み（カタカナ・ひらがな）"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        l.addWidget(self.table, 1)
        for a, b in load_words():
            self._add_row(a, b)

        add = QHBoxLayout()
        self.new_src = QLineEdit()
        self.new_src.setPlaceholderText("例：Ubuntu")
        self.new_yomi = QLineEdit()
        self.new_yomi.setPlaceholderText("例：ウブントゥ")
        b_add = QPushButton("＋ 足す")
        b_add.clicked.connect(lambda *_: self.add_word())
        self.new_yomi.returnPressed.connect(self.add_word)
        add.addWidget(self.new_src, 1)
        add.addWidget(self.new_yomi, 1)
        add.addWidget(b_add)
        l.addLayout(add)

        tl = QHBoxLayout()
        self.test = QLineEdit("Ubuntuでそらみ窓を使ってみたのだ")
        b_test = QPushButton("▶ 試しに聞く")
        b_test.clicked.connect(lambda *_: self.try_listen())
        tl.addWidget(self.test, 1)
        tl.addWidget(b_test)
        l.addLayout(tl)
        self.test_yomi = QLabel()
        self.test_yomi.setStyleSheet("color:#9aa0a8;")
        l.addWidget(self.test_yomi)
        self.test.textChanged.connect(lambda *_: self.show_yomi())
        self.table.itemChanged.connect(lambda *_: self.show_yomi())
        self.show_yomi()

        row = QHBoxLayout()
        b_del = QPushButton("選んだ言葉を消す")
        b_del.clicked.connect(lambda *_: self.delete_rows())
        b_def = QPushButton("はじめの言葉を足し直す")
        b_def.clicked.connect(lambda *_: self.add_defaults())
        row.addWidget(b_del)
        row.addWidget(b_def)
        row.addStretch()
        ok = QPushButton("保存して閉じる")
        ok.setDefault(True)
        ok.clicked.connect(lambda *_: self.save_close())
        cancel = QPushButton("やめる")
        cancel.clicked.connect(lambda *_: self.reject())
        row.addWidget(cancel)
        row.addWidget(ok)
        l.addLayout(row)
        hint = QLabel("登録したあと、もう作ってある声は「声」の画面の「🔄 声を作り直す」で直せます。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#9aa0a8;")
        l.addWidget(hint)

    def _add_row(self, a, b):
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(a))
        self.table.setItem(r, 1, QTableWidgetItem(b))

    def words(self):
        out = []
        for r in range(self.table.rowCount()):
            a = (self.table.item(r, 0).text() if self.table.item(r, 0) else "").strip()
            b = (self.table.item(r, 1).text() if self.table.item(r, 1) else "").strip()
            if a and b:
                out.append([a, b])
        return out

    def add_word(self):
        a, b = self.new_src.text().strip(), self.new_yomi.text().strip()
        if not a or not b:
            return
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0) and self.table.item(r, 0).text().strip() == a:
                self.table.item(r, 1).setText(b)
                break
        else:
            self._add_row(a, b)
        self.new_src.clear()
        self.new_yomi.clear()
        self.new_src.setFocus()
        self.show_yomi()

    def add_defaults(self):
        have = {w[0] for w in self.words()}
        for a, b in DEFAULT_WORDS:
            if a not in have:
                self._add_row(a, b)
        self.show_yomi()

    def delete_rows(self):
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)
        self.show_yomi()

    def show_yomi(self):
        self.test_yomi.setText("読み：" + apply(self.test.text(), self.words()))

    def try_listen(self):
        from .busy import call
        from .voicevox import synthesize
        sid = self.style_id if self.style_id is not None and self.style_id >= 0 else \
            int(QSettings("kirihari-mado", "kirihari-mado").value("yomi/style", 3))
        try:
            wav = call(synthesize, apply(self.test.text(), self.words()), sid)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "読み方の辞書",
                                f"VOICEVOX につながりませんでした。VOICEVOX を起動してから試してください。\n\n{e}")
            return
        path = os.path.join(tempfile.gettempdir(), "kirihari-yomi-test.wav")
        with open(path, "wb") as f:
            f.write(wav)
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            if self.player is None:
                self.player = QMediaPlayer(self)
                self.audio = QAudioOutput(self)
                self.player.setAudioOutput(self.audio)
            self.player.stop()
            self.player.setSource(QUrl())
            self.player.setSource(QUrl.fromLocalFile(path))
            self.player.play()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "読み方の辞書", f"再生できませんでした：{e}")

    def save_close(self):
        try:
            save_words(self.words())
        except OSError as e:
            QMessageBox.warning(self, "読み方の辞書", f"保存できませんでした：{e}")
            return
        self.accept()
