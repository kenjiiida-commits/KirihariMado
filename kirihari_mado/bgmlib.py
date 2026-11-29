"""BGM の登録（ライブラリ）：曲とクレジットをいっしょに保管して、選ぶだけで使えるように"""
from __future__ import annotations

import json
import os
import shutil
import urllib.parse
import uuid
import webbrowser

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from .media import AUDIO_EXT, ext, fmt_time, probe

LIB_DIR = os.path.expanduser("~/.local/share/kirihari-mado/bgm")
LIB_FILE = os.path.join(LIB_DIR, "library.json")


def _search(q):
    return "https://www.google.com/search?q=" + urllib.parse.quote(q)


# (サイト名, 開くページ, クレジットのひな形)
SITES = [
    ("OpenTracks（旧 DOVA-SYNDROME）", "https://opentracks.com/", "BGM：{title} / {artist}（OpenTracks）"),
    ("魔王魂", "https://maou.audio/", "BGM：魔王魂「{title}」"),
    ("甘茶の音楽工房", _search("甘茶の音楽工房"), "BGM：甘茶の音楽工房「{title}」"),
    ("MusMus", _search("MusMus フリーBGM"), "BGM：MusMus「{title}」"),
    ("YouTube オーディオライブラリ", "https://studio.youtube.com/", "BGM：{title} / {artist}"),
    ("その他", "", "BGM：{title} / {artist}"),
]
SITE_NAMES = [s[0] for s in SITES]


def load():
    try:
        with open(LIB_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return [e for e in data.get("items", []) if os.path.exists(e.get("path", ""))]
    except (OSError, ValueError):
        return []


def save(items):
    os.makedirs(LIB_DIR, exist_ok=True)
    tmp = LIB_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"app": "kirihari-mado", "items": items}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, LIB_FILE)


def add(path, title, artist="", site="その他", credit="", url="", mood=""):
    eid = uuid.uuid4().hex[:10]
    d = os.path.join(LIB_DIR, eid)
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, os.path.basename(path))
    shutil.copy2(path, dst)
    e = {"id": eid, "title": title, "artist": artist, "site": site, "credit": credit, "url": url, "mood": mood,
         "orig": os.path.basename(path), "path": dst, "duration": round(probe(dst)["duration"], 1)}
    items = load()
    items.append(e)
    save(items)
    return e


def update(eid, **kw):
    items = load()
    for e in items:
        if e["id"] == eid:
            e.update(kw)
    save(items)


def remove(eid):
    save([e for e in load() if e["id"] != eid])     # ファイルは使っている動画のために残す


def make_credit(site, title, artist):
    tmpl = next((s[2] for s in SITES if s[0] == site), SITES[-1][2])
    if not artist:      # 作曲者が分からないときは「 / 作曲者」の所ごと外す
        tmpl = tmpl.replace(" / {artist}", "")
    return tmpl.format(title=title or "曲名", artist=artist)


def entry_for(path_or_name):
    """ファイルの場所・元のファイル名・曲名から、登録した BGM を探す"""
    if not path_or_name:
        return None
    base = os.path.basename(path_or_name)
    for e in reversed(load()):
        if e["path"] == path_or_name or e.get("orig") == base or e.get("title") == path_or_name \
                or os.path.basename(e["path"]) == base:
            return e
    return None


def credit_for(path):
    e = entry_for(path)
    if not e:
        return ""
    c = e.get("credit") or make_credit(e.get("site"), e.get("title"), e.get("artist"))
    return f"{c} {e['url']}".strip() if e.get("url") else c


def open_site(name):
    for n, url, _ in SITES:
        if n == name and url:
            webbrowser.open(url)


def downloads_dir():
    for d in ("~/ダウンロード", "~/Downloads"):
        p = os.path.expanduser(d)
        if os.path.isdir(p):
            return p
    return os.path.expanduser("~")


# ---------------------------------------------------------------------
# 登録の画面
# ---------------------------------------------------------------------
class BgmRegisterDialog(QDialog):
    def __init__(self, parent, path="", entry=None):
        super().__init__(parent)
        self.settings = QSettings("kirihari-mado", "kirihari-mado")
        self.entry = entry
        self.path = entry["path"] if entry else path
        self.setWindowTitle("BGM を登録する" if entry is None else "登録した BGM を直す")
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.file_label = QLabel()
        self.file_label.setWordWrap(True)
        fr = QHBoxLayout()
        fr.addWidget(self.file_label, 1)
        if entry is None:
            b = QPushButton("選ぶ")
            b.clicked.connect(self.pick)
            fr.addWidget(b)
        stem = os.path.splitext(os.path.basename(self.path))[0] if self.path else ""
        self.title = QLineEdit(entry["title"] if entry else stem)
        self.artist = QLineEdit(entry["artist"] if entry else "")
        self.artist.setPlaceholderText("作曲者（分かれば）")
        self.site = QComboBox()
        self.site.addItems(SITE_NAMES)
        self.site.setCurrentText(entry["site"] if entry else self.settings.value("bgm/site", SITE_NAMES[0]))
        self.mood = QLineEdit(entry.get("mood", "") if entry else "")
        self.mood.setPlaceholderText("例：明るい・のんびり・解説向け（探すときの目印）")
        self.credit = QLineEdit(entry["credit"] if entry else "")
        self.url = QLineEdit(entry["url"] if entry else "")
        self.url.setPlaceholderText("曲のページの URL（分かれば）")
        f.addRow("ファイル", fr)
        f.addRow("曲名", self.title)
        f.addRow("作曲者", self.artist)
        f.addRow("サイト", self.site)
        f.addRow("雰囲気", self.mood)
        f.addRow("クレジット", self.credit)
        f.addRow("曲の URL", self.url)
        lay.addLayout(f)
        n = QLabel("クレジットは、サイトに合わせたひな形が自動で入ります。サイトや作曲者が決めた書き方があれば、"
                   "その通りに直してください。")
        n.setWordWrap(True)
        n.setStyleSheet("color:#888;")
        lay.addWidget(n)
        bb = QDialogButtonBox()
        ok = bb.addButton("🎵 登録する" if entry is None else "保存する", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setDefault(True)
        bb.addButton("やめる", QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self.ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._auto = not (entry and entry.get("credit"))
        for w in (self.title, self.artist):
            w.textChanged.connect(self.fill_credit)
        self.site.currentTextChanged.connect(self.fill_credit)
        self.credit.textEdited.connect(lambda _: setattr(self, "_auto", False))
        self.resize(560, 0)
        self.show_file()
        self.fill_credit()

    def show_file(self):
        self.file_label.setText(os.path.basename(self.path) if self.path else "（まだ選んでいません）")

    def pick(self):
        flt = "音楽 (" + " ".join("*" + e for e in sorted(AUDIO_EXT)) + ")"
        p, _ = QFileDialog.getOpenFileName(self, "BGM のファイルを選ぶ", downloads_dir(), flt)
        if p:
            self.path = p
            if not self.title.text().strip():
                self.title.setText(os.path.splitext(os.path.basename(p))[0])
            self.show_file()

    def fill_credit(self):
        if self._auto:
            self.credit.setText(make_credit(self.site.currentText(), self.title.text().strip(),
                                            self.artist.text().strip()))

    def ok(self):
        if not self.path:
            QMessageBox.information(self, "BGM の登録", "曲のファイルを選んでください。")
            return
        if not self.title.text().strip():
            QMessageBox.information(self, "BGM の登録", "曲名を入れてください。")
            return
        self.settings.setValue("bgm/site", self.site.currentText())
        kw = dict(title=self.title.text().strip(), artist=self.artist.text().strip(), site=self.site.currentText(),
                  credit=self.credit.text().strip(), url=self.url.text().strip(), mood=self.mood.text().strip())
        if self.entry is None:
            self.result_entry = add(self.path, **kw)
        else:
            update(self.entry["id"], **kw)
            self.result_entry = dict(self.entry, **kw)
        self.accept()


class BgmLibraryDialog(QDialog):
    """登録した BGM から選ぶ／サイトを開く"""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.chosen = None
        self.picked_file = None
        self.setWindowTitle("🎵 BGM")
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        sr = QHBoxLayout()
        sr.addWidget(QLabel("🌐 探しに行く："))
        for name, url, _ in SITES:
            if url:
                b = QPushButton(name.split("（")[0])
                b.setToolTip(url)
                b.clicked.connect(lambda _=False, n=name: self.go_site(n))
                sr.addWidget(b)
        sr.addStretch()
        lay.addLayout(sr)
        tip = QLabel("サイトで聞いて、利用規約を確かめてからダウンロードしてください。ダウンロードした曲は、"
                     "きりはり窓が「ダウンロード」フォルダで見つけて「登録しますか？」と聞きます。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#888;")
        lay.addWidget(tip)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["曲名", "作曲者", "サイト", "長さ", "雰囲気", "クレジット"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 200)
        self.tree.setColumnWidth(1, 100)
        self.tree.setColumnWidth(2, 120)
        self.tree.setColumnWidth(3, 60)
        self.tree.itemDoubleClicked.connect(lambda *_: self.use())
        lay.addWidget(self.tree, 1)
        row = QHBoxLayout()
        self.play_btn = QPushButton("▶ 聞く")
        self.play_btn.clicked.connect(self.toggle_play)
        row.addWidget(self.play_btn)
        for text, slot in (("＋ 登録", self.register), ("✏ 直す", self.edit), ("🗑 登録から消す", self.delete),
                           ("📁 登録せずにファイルから", self.pick_file)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        use = QPushButton("このBGMを使う")
        use.setStyleSheet("QPushButton{background:#2b7de9; color:white; font-weight:bold; padding:6px 14px;}")
        use.clicked.connect(self.use)
        close = QPushButton("閉じる")
        close.clicked.connect(self.reject)
        row.addWidget(use)
        row.addWidget(close)
        lay.addLayout(row)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.playbackStateChanged.connect(
            lambda st: self.play_btn.setText("⏹ 止める" if st == QMediaPlayer.PlaybackState.PlayingState else "▶ 聞く"))
        self.reload()

    def reload(self, select_id=None):
        self.items = load()
        self.tree.clear()
        for e in self.items:
            it = QTreeWidgetItem([e["title"], e.get("artist", ""), e.get("site", "").split("（")[0],
                                  fmt_time(e.get("duration", 0))[:-3], e.get("mood", ""), credit_for(e["path"])])
            self.tree.addTopLevelItem(it)
        if self.items:
            k = next((i for i, e in enumerate(self.items) if e["id"] == select_id), 0)
            self.tree.setCurrentItem(self.tree.topLevelItem(k))

    def cur(self):
        it = self.tree.currentItem()
        if it is None:
            return None
        i = self.tree.indexOfTopLevelItem(it)
        return self.items[i] if 0 <= i < len(self.items) else None

    def go_site(self, name):
        open_site(name)
        if hasattr(self.win, "start_download_watch"):
            self.win.start_download_watch()

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.stop()
            return
        e = self.cur()
        if e:
            self.player.setSource(QUrl.fromLocalFile(e["path"]))
            self.audio.setVolume(0.6)
            self.player.play()

    def register(self, path=""):
        d = BgmRegisterDialog(self, path=path if isinstance(path, str) else "")
        if d.exec() == QDialog.DialogCode.Accepted:
            self.reload(d.result_entry["id"])

    def edit(self):
        e = self.cur()
        if e:
            d = BgmRegisterDialog(self, entry=e)
            if d.exec() == QDialog.DialogCode.Accepted:
                self.reload(e["id"])

    def delete(self):
        e = self.cur()
        if e and QMessageBox.question(self, "BGM", f"「{e['title']}」を登録から消しますか？",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) \
                == QMessageBox.StandardButton.Yes:
            remove(e["id"])
            self.reload()

    def pick_file(self):
        flt = "音楽 (" + " ".join("*" + e for e in sorted(AUDIO_EXT)) + ")"
        p, _ = QFileDialog.getOpenFileName(self, "BGM を選ぶ", self.win._last_dir("bgm"), flt)
        if p:
            self.picked_file = p
            self.accept()

    def use(self):
        e = self.cur()
        if e:
            self.chosen = e
            self.accept()

    def done(self, r):
        self.player.stop()
        super().done(r)
