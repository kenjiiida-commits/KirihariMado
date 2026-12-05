"""立ち絵の登録（ライブラリ）：絵とクレジットをいっしょに保管して、選ぶだけで使えるように"""
from __future__ import annotations

import json
import os
import shutil
import uuid

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout)

LIB_DIR = os.path.expanduser("~/.local/share/kirihari-mado/library")
LIB_FILE = os.path.join(LIB_DIR, "library.json")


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


def _copy_in(src, eid, stem):
    d = os.path.join(LIB_DIR, eid)
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, stem + os.path.splitext(src)[1].lower())
    if os.path.abspath(src) != os.path.abspath(dst):
        shutil.copy2(src, dst)
    return dst


def add(chara, label, path, path_open="", credit="", url=""):
    eid = uuid.uuid4().hex[:10]
    e = {"id": eid, "chara": chara, "label": label or chara, "credit": credit, "url": url,
         "path": _copy_in(path, eid, "close"), "path_open": _copy_in(path_open, eid, "open") if path_open else ""}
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
    """登録から外す（絵のファイルは、作った動画で使っているかもしれないので残す）"""
    items = [e for e in load() if e["id"] != eid]
    save(items)


def find_by_chara(name):
    """キャラ名（台本の「名前：」）で探す。いちばん新しく登録したもの"""
    hits = [e for e in load() if e.get("chara") == name]
    return hits[-1] if hits else None


def credit_text(e):
    s = (e.get("credit") or "").strip()
    if e.get("url"):
        s = f"{s} {e['url']}".strip()
    return s


# ---------------------------------------------------------------------
# 登録の画面
# ---------------------------------------------------------------------
class RegisterDialog(QDialog):
    def __init__(self, win, entry=None, chara="", parent=None):
        # 親は、開いた画面（「登録した立ち絵」など）にする。メインの窓にすると、
        # この画面が後ろに隠れて、前の画面が固まったように見えてしまう
        super().__init__(parent or win)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.win = win
        self.entry = entry
        self.setWindowTitle("立ち絵を登録する" if entry is None else "登録した立ち絵を直す")
        self.path = entry["path"] if entry else ""
        self.path_open = entry["path_open"] if entry else ""
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.chara = QLineEdit(entry["chara"] if entry else chara)
        self.chara.setPlaceholderText("例：ずんだもん（台本の「名前：」と同じにする）")
        self.label = QLineEdit(entry["label"] if entry else "")
        self.label.setPlaceholderText("例：ずんだもん・自作AI版（区別したいとき）")
        self.credit = QLineEdit(entry["credit"] if entry else "")
        self.credit.setPlaceholderText("例：立ち絵：○○さん　／　自作（生成AI）")
        self.url = QLineEdit(entry["url"] if entry else "")
        self.url.setPlaceholderText("例：https://… （入手先。なければ空で OK）")
        self.p1 = QLabel()
        self.p2 = QLabel()
        for l in (self.p1, self.p2):
            l.setWordWrap(True)
        r1 = QHBoxLayout()
        r1.addWidget(self.p1, 1)
        b1 = QPushButton("選ぶ")
        b1.clicked.connect(lambda: self.pick("path"))
        r1.addWidget(b1)
        r2 = QHBoxLayout()
        r2.addWidget(self.p2, 1)
        b2 = QPushButton("選ぶ")
        b2.clicked.connect(lambda: self.pick("path_open"))
        b3 = QPushButton("なし")
        b3.clicked.connect(lambda: (setattr(self, "path_open", ""), self.show_paths()))
        r2.addWidget(b2)
        r2.addWidget(b3)
        f.addRow("キャラ名", self.chara)
        f.addRow("絵の名前", self.label)
        f.addRow("口を閉じた絵", r1)
        f.addRow("口を開けた絵", r2)
        self.rig = dict((k, entry[k]) for k in ("rig", "rig_dir", "blink", "blink_every")
                        if entry and entry.get(k) not in (None, "", {})) if entry else {}
        r3 = QHBoxLayout()
        self.rig_lab = QLabel()
        r3.addWidget(self.rig_lab, 1)
        b4 = QPushButton("👄 作る")
        b4.setToolTip("口を閉じた絵の、目と口をマウスで囲むと、口パクとまばたきの絵を自動で作ります")
        b4.clicked.connect(lambda *_: self.make_rig())
        r3.addWidget(b4)
        b5 = QPushButton("なし")
        b5.clicked.connect(lambda *_: (setattr(self, "rig", {}), self.show_paths()))
        r3.addWidget(b5)
        f.addRow("目と口パク", r3)
        f.addRow("クレジット", self.credit)
        f.addRow("入手先の URL", self.url)
        lay.addLayout(f)
        n = QLabel("クレジットは「投稿の準備」の概要欄に自動で入ります。立ち絵の利用規約で決められた書き方があれば、"
                   "その通りに書いてください。")
        n.setWordWrap(True)
        n.setStyleSheet("color:#888;")
        lay.addWidget(n)
        bb = QDialogButtonBox()
        ok = bb.addButton("📚 登録する" if entry is None else "保存する", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setDefault(True)
        bb.addButton("やめる", QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self.ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(560, 0)
        self.show_paths()

    def make_rig(self):
        from .rig import build_rig
        if not self.path:
            QMessageBox.information(self, "立ち絵の登録", "先に「口を閉じた絵」を選んでください。")
            return
        r = build_rig(self, self.path, self.rig.get("rig"), self.rig.get("blink", True),
                      self.rig.get("blink_every", 4.0))
        if r is not None:
            if r.get("path"):           # PSD から作り直した：ふだんの顔の絵も新しくなる
                self.path = r.pop("path")
            self.rig = r
            self.show_paths()

    def show_paths(self):
        psd = (self.rig.get("rig") or {}).get("psd")
        self.rig_lab.setText(("✅ PSD から作った口パク・まばたきあり" if psd else
                              "✅ 1 枚の絵から作った口パク・まばたきあり") if self.rig.get("rig_dir")
                             else "（なし：口を開けた絵があれば、それで口パク）")
        self.p1.setText(os.path.basename(self.path) if self.path else "（まだ選んでいません）")
        self.p2.setText(os.path.basename(self.path_open) if self.path_open else "（なし：ぴょこぴょこ動きます）")

    def pick(self, attr):
        from .main import CHARA_FILTER, IMAGE_FILTER
        path, _ = QFileDialog.getOpenFileName(self, "立ち絵の画像を選ぶ", self.win._last_dir("chara"),
                                              CHARA_FILTER if attr == "path" else IMAGE_FILTER)
        if not path:
            return
        self.win._remember_dir("chara", path)
        if path.lower().endswith(".psd"):
            if attr != "path":
                QMessageBox.information(self, "立ち絵の登録", "PSD は「口を閉じた絵」のほうで選んでください。\n"
                                        "PSD の口のレイヤーから、口パクの絵を自動で作ります。")
                return
            from .psdtachie import psd_tachie
            r = psd_tachie(self, path)
            if r is None:
                return
            self.path = r.pop("path")
            self.path_open = ""
            self.rig = r
            if not self.label.text().strip():
                self.label.setText(os.path.splitext(os.path.basename(path))[0][:30])
            self.show_paths()
            return
        res = self.win.make_transparent(path, None, ask=True, parent=self)
        if res is None:
            return
        setattr(self, attr, res[0])
        self.show_paths()

    def ok(self):
        if not self.chara.text().strip():
            QMessageBox.information(self, "立ち絵の登録", "キャラ名を入れてください。")
            return
        if not self.path:
            QMessageBox.information(self, "立ち絵の登録", "口を閉じた絵を選んでください。")
            return
        if not self.credit.text().strip():
            r = QMessageBox.question(self, "立ち絵の登録", "クレジットが空です。このまま登録しますか？\n"
                                     "（自分で描いた・作った絵なら「自作」などと書いておくと安心です）",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return
        kw = dict(chara=self.chara.text().strip(), label=self.label.text().strip() or self.chara.text().strip(),
                  credit=self.credit.text().strip(), url=self.url.text().strip())
        if self.entry is None:
            self.result_entry = add(path=self.path, path_open=self.path_open, **kw)
            if self.rig:
                update(self.result_entry["id"], **self.rig)
                self.result_entry.update(self.rig)
        else:
            eid = self.entry["id"]
            if self.path != self.entry["path"]:
                kw["path"] = _copy_in(self.path, eid, "close")
            if self.path_open != self.entry["path_open"]:
                kw["path_open"] = _copy_in(self.path_open, eid, "open") if self.path_open else ""
            kw.update(rig=self.rig.get("rig", {}), rig_dir=self.rig.get("rig_dir", ""),
                      blink=self.rig.get("blink", True), blink_every=self.rig.get("blink_every", 4.0))
            update(eid, **kw)
            self.result_entry = dict(self.entry, **kw)
        self.accept()


class LibraryDialog(QDialog):
    """登録した立ち絵から選ぶ"""

    def __init__(self, win, for_cast=None):
        super().__init__(win)
        self.win = win
        self.for_cast = for_cast      # 選んでいるキャラ（その絵を入れかえる）
        self.chosen = None
        self.setWindowTitle("📚 登録した立ち絵")
        self.resize(760, 560)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("使いたい立ち絵を選んでください。台本の「名前：」とキャラ名が同じなら、"
                             "次からは自動で付きます。\n新しい立ち絵は、画像をこの画面にドラッグするだけで登録できます。"))
        self.setAcceptDrops(True)
        self.list = QListWidget()
        # 縦に並べる表示（アイコンを並べる表示は、環境によって画面が固まることがあるため）
        self.list.setViewMode(QListWidget.ViewMode.ListMode)
        self.list.setIconSize(QSize(72, 96))
        self.list.setSpacing(4)
        self.list.itemDoubleClicked.connect(lambda _: self.use())
        self.list.currentRowChanged.connect(self.show_info)
        lay.addWidget(self.list, 1)
        self.info = QLabel()
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        row = QHBoxLayout()
        quick = QPushButton("📥 かんたん登録")
        quick.setToolTip("画像を選ぶだけで登録（背景も自動で消します）。この画面に画像をドラッグしても登録できます")
        quick.setStyleSheet("QPushButton{font-weight:bold; padding:6px 12px;}")
        quick.clicked.connect(lambda *_: self.quick())
        row.addWidget(quick)
        for text, slot in (("＋ くわしく登録", self.register), ("✏ 直す", self.edit), ("🗑 登録から消す", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(lambda *_, f=slot: f())
            row.addWidget(b)
        row.addStretch()
        self.use_btn = QPushButton("このキャラに使う" if for_cast is not None else "キャラとして追加")
        self.use_btn.setStyleSheet("QPushButton{background:#2b7de9; color:white; font-weight:bold; padding:6px 14px;}")
        self.use_btn.clicked.connect(self.use)
        close = QPushButton("閉じる")
        close.setAutoDefault(False)
        close.clicked.connect(lambda: self.done(QDialog.DialogCode.Rejected))
        row.addWidget(self.use_btn)
        row.addWidget(close)
        lay.addLayout(row)
        self.reload()

    def reload(self, select_id=None):
        self.items = load()
        self.list.clear()
        for e in self.items:
            img = QImage(e["path"])
            pm = QPixmap.fromImage(img.scaled(72, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation)) if not img.isNull() else QPixmap()
            it = QListWidgetItem(QIcon(pm), f"  {e['label']}（キャラ名：{e['chara']}）")
            self.list.addItem(it)
        if select_id:
            for i, e in enumerate(self.items):
                if e["id"] == select_id:
                    self.list.setCurrentRow(i)
        elif self.items:
            want = self.for_cast.name if self.for_cast is not None else None
            k = next((i for i, e in enumerate(self.items) if e["chara"] == want), 0)
            self.list.setCurrentRow(k)
        self.show_info(self.list.currentRow())
        if not self.items:
            self.info.setText("まだ登録した立ち絵がありません。「＋ 新しく登録」から登録してください。")

    def cur(self):
        i = self.list.currentRow()
        return self.items[i] if 0 <= i < len(self.items) else None

    def show_info(self, _):
        e = self.cur()
        self.use_btn.setEnabled(e is not None)
        if e:
            cr = credit_text(e) or "（クレジット未記入）"
            self.info.setText(f"キャラ名：{e['chara']}　／　口パク：{'目と口パク（1枚の絵から）' if e.get('rig_dir') else ('あり' if e.get('path_open') else 'なし')}\n"
                              f"クレジット：{cr}")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls()
                 if u.toLocalFile().lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp", ".psd"))]
        if files:
            self.quick(files)

    def quick(self, files=None):
        from .quickreg import QuickRegisterDialog
        if not files:
            from .main import CHARA_FILTER
            files, _ = QFileDialog.getOpenFileNames(self, "立ち絵の画像・PSD を選ぶ（何枚でも）",
                                                    self.win._last_dir("chara"), CHARA_FILTER)
            if not files:
                return
        from .psdtachie import expand_psd
        files, rigs = expand_psd(self, files)
        if not files:
            return
        chara = self.for_cast.name if self.for_cast is not None else ""
        d = QuickRegisterDialog(self.win, files, chara=chara, use_now=False, parent=self, rigs=rigs)
        d.use_now.setVisible(False)          # 使うかどうかは、この画面で選ぶ
        if d.exec() == QDialog.DialogCode.Accepted and d.entries:
            self.reload(d.entries[-1]["id"])

    def register(self):
        chara = self.for_cast.name if self.for_cast is not None else ""
        d = RegisterDialog(self.win, chara=chara, parent=self)
        if d.exec() == QDialog.DialogCode.Accepted:
            self.reload(d.result_entry["id"])

    def edit(self):
        e = self.cur()
        if e:
            d = RegisterDialog(self.win, entry=e, parent=self)
            if d.exec() == QDialog.DialogCode.Accepted:
                self.reload(e["id"])

    def delete(self):
        e = self.cur()
        if e and QMessageBox.question(self, "立ち絵", f"「{e['label']}」を登録から消しますか？\n"
                                      "（今の動画に入っている立ち絵はそのまま残ります）",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) \
                == QMessageBox.StandardButton.Yes:
            remove(e["id"])
            self.reload()

    def use(self):
        e = self.cur()
        if e:
            self.chosen = e
            self.accept()
