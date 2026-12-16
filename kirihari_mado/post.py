"""投稿の準備：チャプター・概要欄（クレジット表記つき）・字幕ファイル"""
from __future__ import annotations

import os
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout,
                               QWidget)

DEFAULT_TAGS = "#Ubuntu #Linux #ずんだもん #自作ソフト"
DEFAULT_CHANNEL = "このチャンネルでは、WindowsからUbuntuに来た人が便利に使えるソフトを紹介しています。\nよかったらチャンネル登録お願いします！"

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


SKIP_CH = ("はじめに", "まとめ", "おわりに", "さいごに", "オープニング", "エンディング")


def highlights(proj):
    """チャプターから見どころ（はじめに・まとめ以外）"""
    out = []
    for c in sorted(proj.chapters, key=lambda c: c.t):
        t = c.title.strip()
        if t and t not in SKIP_CH and t not in out:
            out.append(t)
    return out


def cast_names(proj):
    return [c.name for c in proj.casts if c.name and not c.name.startswith("キャラ")]


def title_ideas(proj, subject, catch):
    """タイトルの案をいくつか作る"""
    subject = subject.strip()
    catch = catch.strip()
    hl = highlights(proj)
    names = cast_names(proj)
    q = f"「{subject}」" if subject else ""
    ideas = []
    has_u = "ubuntu" in catch.lower()     # 「Ubuntu」が二度出ないように
    if len(hl) >= 2:
        ideas.append(f"{'【自作ソフト】' if has_u else '【Ubuntu】'}{hl[0]}から{hl[-1]}まで！{catch}{q}")
    if subject:
        ideas.append(f"【自作ソフト】{catch}{q}を紹介します{'【無料】' if has_u else '【Ubuntu・無料】'}")
        if names:
            ideas.append(f"{'と'.join(names[:2])}が{q}を使ってみた【Ubuntu】")
        ideas.append(f"Windowsから来た人へ｜Ubuntuでは{q}が便利【無料ソフト】")
    if hl:
        ideas.append(f"{'・'.join(hl[:3])}…{q}でぜんぶできる！【Ubuntu】")
    if not ideas:
        ideas.append("（「紹介するもの」を書くと、タイトルの案が出ます）")
    seen, out = set(), []
    for t in ideas:
        t = re.sub(r"\s+", " ", t).strip()
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def intro_block(proj, post):
    """説明文の最初の部分（紹介・見どころ・リンク・ハッシュタグ）"""
    subject = (post.get("subject") or "").strip()
    catch = (post.get("catch") or "").strip()
    url = (post.get("url") or "").strip()
    hl = highlights(proj)
    lines = []
    if hl and subject:
        lines.append(f"{'、'.join(hl[:4])}{'など' if len(hl) > 4 else ''}——")
        lines.append(f"{catch}「{subject}」で見ていきます。" if catch else f"「{subject}」で見ていきます。")
    elif subject:
        lines.append(f"{catch}「{subject}」を紹介します。" if catch else f"「{subject}」を紹介します。")
    else:
        lines.append("（ここに動画の説明を一言）")
    if hl:
        lines += ["", "▼ 見どころ"] + [f"・{h}" for h in hl[:8]]
    if url:
        lines += ["", f"▼ {subject or 'ソフト'}のダウンロード", url]
    extra = (post.get("channel") or "").strip()
    if extra:
        lines += ["", extra]
    return "\n".join(lines)


def hashtags(post):
    tags = (post.get("hashtags") or "").split()
    return " ".join(t if t.startswith("#") else "#" + t for t in tags)


def kiki_description(proj, post):
    """きき窓から作った動画：きき窓の概要欄に、目次と BGM のクレジットを足す"""
    from .bgmlib import credit_for
    chap, _ = chapter_lines(proj)
    parts = [post.get("kiki_desc", "").strip()]
    if chap:
        parts += ["", "■ 目次", chap]
    if proj.bgm.path:
        bc = proj.bgm.credit or credit_for(proj.bgm.path) or \
            f"BGM：{os.path.splitext(os.path.basename(proj.bgm.path))[0]}（音源の名前・URLを書いてください）"
        parts += ["", "■ BGM", bc]
    parts += ["", "■ 使ったソフト", "きき窓（条文・判例の読み上げ）・きりはり窓（Ubuntu 用の動画編集ソフト） " + REPO_URL]
    tags = hashtags(post)
    if tags:
        parts += ["", tags]
    return "\n".join(parts)


def description(proj, title, post=None):
    post = post or {}
    if (post.get("kiki_desc") or proj.post.get("kiki_desc")):
        return kiki_description(proj, {**proj.post, **post})
    chap, _ = chapter_lines(proj)
    parts = [intro_block(proj, post), ""]
    if chap:
        parts += ["■ 目次", chap, ""]
    credit = [f"VOICEVOX:{n}" for n in voicevox_names(proj)]
    from .bgmlib import credit_for
    songs = ([(proj.bgm.path, proj.bgm.credit)] if proj.bgm.path else []) + \
        [(p.get("path", ""), p.get("credit", "")) for p in (getattr(proj.bgm, "parts", None) or []) if p.get("path")]
    seen_bgm = set()
    for path, cr in songs:            # 途中で切り替えた曲も、すべてクレジットに入れる
        if path in seen_bgm:
            continue
        seen_bgm.add(path)
        bc = cr or credit_for(path)
        credit.append(bc or f"BGM：{os.path.splitext(os.path.basename(path))[0]}（音源の名前・URLを書いてください）")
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
    tags = hashtags(post)
    if tags:
        parts += ["", tags]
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
        st = win.settings
        post = P.post
        # 前の動画で書いたリンクやハッシュタグを、はじめの値にする
        post.setdefault("url", "")
        post.setdefault("hashtags", st.value("post/hashtags", DEFAULT_TAGS))
        post.setdefault("channel", st.value("post/channel", DEFAULT_CHANNEL))
        tabs = QTabWidget()

        # タイトル・紹介
        w0 = QWidget()
        l0 = QVBoxLayout(w0)
        l0.addWidget(QLabel("下の 3 つを書くと、タイトルの案と概要欄の下書きを作ります。"))
        f0 = QFormLayout()
        self.subject = QLineEdit(post.get("subject", ""))
        self.subject.setPlaceholderText("例：そらみ窓")
        self.catch = QLineEdit(post.get("catch", ""))
        self.catch.setPlaceholderText("例：Ubuntuで動く宇宙シミュレーター")
        self.url = QLineEdit(post.get("url", ""))
        self.url.setPlaceholderText("例：https://github.com/kenjiiida-commits/SoramiMado/releases")
        self.tags = QLineEdit(post.get("hashtags", ""))
        self.channel = QPlainTextEdit(post.get("channel", ""))
        self.channel.setFixedHeight(64)
        f0.addRow("紹介するもの", self.subject)
        f0.addRow("一言でいうと", self.catch)
        f0.addRow("ダウンロード先", self.url)
        f0.addRow("ハッシュタグ", self.tags)
        f0.addRow("チャンネルの一言", self.channel)
        l0.addLayout(f0)
        l0.addWidget(QLabel("タイトルの案（クリックすると下に入ります。YouTube のタイトルは 100 文字まで）"))
        self.ideas = QListWidget()
        self.ideas.itemDoubleClicked.connect(lambda it: self.title.setText(it.data(Qt.ItemDataRole.UserRole)))
        self.ideas.itemClicked.connect(lambda it: self.title.setText(it.data(Qt.ItemDataRole.UserRole)))
        l0.addWidget(self.ideas, 1)
        tr = QHBoxLayout()
        self.title = QLineEdit(post.get("title", ""))
        self.title.setPlaceholderText("タイトル（案から選ぶか、自分で書く）")
        self.title_len = QLabel()
        bt = QPushButton("📋 コピー")
        bt.clicked.connect(lambda *_: self.copy(self.title.text(), "タイトル"))
        tr.addWidget(QLabel("タイトル"))
        tr.addWidget(self.title, 1)
        tr.addWidget(self.title_len)
        tr.addWidget(bt)
        l0.addLayout(tr)
        tabs.addTab(w0, "🏷 タイトル")

        # 概要欄
        w1 = QWidget()
        l1 = QVBoxLayout(w1)
        l1.addWidget(QLabel("YouTube Studio の「説明」にそのまま貼り付けられます。（ ）の所は書きかえてください。"))
        self.desc = QPlainTextEdit(post.get("description") or description(P, title, post))
        l1.addWidget(self.desc, 1)
        r1 = QHBoxLayout()
        bre = QPushButton("↻ 下書きを作り直す")
        bre.setToolTip("「タイトル」のページに書いた内容から、もう一度作ります（自分で書き足した所は消えます）")
        bre.clicked.connect(lambda *_: self.redo_desc())
        b1 = QPushButton("📋 コピーする")
        b1.clicked.connect(lambda: self.copy(self.desc.toPlainText(), "概要欄"))
        r1.addWidget(bre)
        r1.addStretch()
        r1.addWidget(b1)
        l1.addLayout(r1)
        tabs.addTab(w1, "📝 概要欄")
        self._desc_auto = self.desc.toPlainText()
        self._title_auto = ""
        for e in (self.subject, self.catch, self.url, self.tags):
            e.textChanged.connect(lambda *_: self.on_inputs())
        self.channel.textChanged.connect(lambda *_: self.on_inputs())
        self.title.textChanged.connect(lambda *_: self.on_title())
        self.desc.textChanged.connect(lambda *_: self.save_post())
        self.on_inputs()
        self.on_title()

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

    def _post_inputs(self):
        return {"subject": self.subject.text(), "catch": self.catch.text(), "url": self.url.text(),
                "hashtags": self.tags.text(), "channel": self.channel.toPlainText()}

    def on_inputs(self):
        P = self.win.proj
        ideas = title_ideas(P, self.subject.text(), self.catch.text())
        self.ideas.clear()
        for t in ideas:
            self.ideas.addItem(f"{t}　（{len(t)} 文字）")
            self.ideas.item(self.ideas.count() - 1).setData(Qt.ItemDataRole.UserRole, t)
        # 自分で書いていなければ、いちばん上の案をタイトルに入れておく
        cur = self.title.text().strip()
        if (not cur or cur == self._title_auto) and ideas and self.subject.text().strip():
            self.title.blockSignals(True)
            self.title.setText(ideas[0])
            self.title.blockSignals(False)
            self._title_auto = ideas[0]
            self.on_title()
        # 自分で書きかえていなければ、概要欄の下書きもいっしょに直す
        if self.desc.toPlainText() == self._desc_auto:
            self.redo_desc()
        self.save_post()

    def redo_desc(self):
        P = self.win.proj
        text = description(P, self.title.text(), self._post_inputs())
        self.desc.blockSignals(True)
        self.desc.setPlainText(text)
        self.desc.blockSignals(False)
        self._desc_auto = text
        self.save_post()

    def on_title(self):
        n = len(self.title.text())
        self.title_len.setText(f"{n} 文字")
        self.title_len.setStyleSheet("color:#d04040;" if n > 100 else "color:#9aa0a8;")
        self.save_post()

    def save_post(self):
        P = self.win.proj
        new = dict(self._post_inputs(), title=self.title.text())
        d = self.desc.toPlainText()
        new["description"] = "" if d == self._desc_auto else d   # 自分で書きかえた時だけ残す
        if any(P.post.get(k, "") != v for k, v in new.items()):
            P.post.update(new)
            self.win.dirty = True
            self.win.update_title()
        st = self.win.settings
        st.setValue("post/hashtags", self.tags.text())
        st.setValue("post/channel", self.channel.toPlainText())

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
