"""PSD の立ち絵から、口パク・まばたきつきの立ち絵を作る画面

PSD は、目・口などがレイヤーに分かれている。
1. 表示するレイヤーを選んで、ふだんの顔（口を閉じて、目を開けた絵）を作る
2. 「目」と「口」のフォルダから、半目・閉じ目・少し開けた口・大きく開けた口を選ぶ
3. 口 3 段階 × 目 3 段階 = 9 枚の絵を作る（1 枚の絵から作る口パクと同じ形で保存する）
"""
from __future__ import annotations

import os
import shutil
import uuid

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QProgressDialog,
                               QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .psd import Psd, PsdError, _qimage, changed_rect, fix_state, set_visible
from .rig import RIG_ROOT, blink_level

# 名前から、それらしいものを選ぶ手がかり
EYE_DIR = ("目", "eye", "め")
MOUTH_DIR = ("口", "mouth", "くち")
EYE_CLOSE = ("閉", "とじ", "UU", "uu", "にっこり", "ニッコリ", "笑", "^", "＾", "close", "つむ", "ー", "－")
EYE_HALF = ("半", "細", "じと", "ジト", "half", "眠", "ねむ")
MOUTH_OPEN = ("ほあー", "あー", "おー", "わー", "ぱ", "open", "開", "大", "叫", "ほあ", "あ")
MOUTH_HALF = ("ほあ", "ほ", "お", "う", "い", "小", "半", "む", "ん", "は")


def _has(name, keys):
    return any(k in name for k in keys)


class PsdTachieDialog(QDialog):
    def __init__(self, parent, psd: Psd, saved=None):
        super().__init__(parent)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.psd = psd
        saved = saved or {}
        self.setWindowTitle("🎨 PSD の立ち絵から作る — " + os.path.basename(psd.path))
        self.resize(1180, 760)
        st = saved.get("state")
        if st:
            st = {int(k): bool(v) for k, v in st.items()}
            base = psd.default_state()
            base.update(st)
            self.state = fix_state(psd.root, base)
        else:
            self.state = psd.default_state()

        # ---- 左：レイヤーの木
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        t = QLabel("<b>① ふだんの顔を作る</b><br>表示するレイヤーにチェック。"
                   "<span style='color:#888'>◉ は同じフォルダの中で 1 つだけ選べます</span>")
        t.setWordWrap(True)
        ll.addWidget(t)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.items = {}
        self._fill(psd.root, self.tree.invisibleRootItem())
        self.tree.itemChanged.connect(self.on_item)
        ll.addWidget(self.tree, 1)
        rb = QPushButton("PSD のはじめの表示にもどす")
        rb.clicked.connect(self.reset)
        ll.addWidget(rb)

        # ---- まん中：見本
        mid = QWidget()
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(0, 0, 0, 0)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(320, 420)
        self.preview.setStyleSheet("background:#5a7a5a;")
        ml.addWidget(self.preview, 1)
        self.pv_note = QLabel("しゃべっているところと、まばたきを見本で動かしています")
        self.pv_note.setStyleSheet("color:#888;")
        self.pv_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ml.addWidget(self.pv_note)

        # ---- 右：目と口
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        t2 = QLabel("<b>② 目と口の動きを選ぶ</b><br>名前から自動で選んでいます。ちがっていたら選び直してください。")
        t2.setWordWrap(True)
        rl.addWidget(t2)
        self.groups = [g for g in psd.layers() if g.group and any(c.radio for c in g.children)]
        if not self.groups:     # 「*」がない PSD：レイヤーが 2 つ以上あるフォルダを候補にする
            self.groups = [g for g in psd.layers() if g.group and len(g.children) >= 2]

        eye = QGroupBox("👁 目")
        ef = QFormLayout(eye)
        self.eye_dir = QComboBox()
        self.eye_half = QComboBox()
        self.eye_close = QComboBox()
        ef.addRow("目のフォルダ", self.eye_dir)
        ef.addRow("半目", self.eye_half)
        ef.addRow("閉じた目", self.eye_close)
        self.blink = QCheckBox("ときどきまばたきする")
        self.blink.setChecked(saved.get("blink", True))
        self.every = QDoubleSpinBox()
        self.every.setRange(1.5, 15.0)
        self.every.setSingleStep(0.5)
        self.every.setSuffix(" 秒くらいごと")
        self.every.setValue(saved.get("blink_every", 4.0))
        ef.addRow("", self.blink)
        ef.addRow("まばたき", self.every)
        rl.addWidget(eye)

        mouth = QGroupBox("👄 口")
        mf = QFormLayout(mouth)
        self.mouth_dir = QComboBox()
        self.mouth_half = QComboBox()
        self.mouth_open = QComboBox()
        mf.addRow("口のフォルダ", self.mouth_dir)
        mf.addRow("少し開けた口", self.mouth_half)
        mf.addRow("大きく開けた口", self.mouth_open)
        rl.addWidget(mouth)
        note = QLabel("「ふだんの顔」の口は閉じた口、目は開いた目にしておいてください。\n"
                      "フォルダが見つからないときは「（使わない）」のままでも作れます（ぴょこぴょこ動きます）。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#888;")
        rl.addWidget(note)
        rl.addStretch(1)
        bb = QDialogButtonBox()
        self.ok_btn = bb.addButton("✔ この立ち絵を使う", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton("やめる", QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self.accept_it)
        bb.rejected.connect(self.reject)
        rl.addWidget(bb)

        sp = QSplitter()
        sp.addWidget(left)
        sp.addWidget(mid)
        sp.addWidget(right)
        sp.setSizes([360, 440, 380])
        lay = QHBoxLayout(self)
        lay.addWidget(sp)

        # 目と口のフォルダ
        for cb in (self.eye_dir, self.mouth_dir):
            cb.addItem("（使わない）", 0)
            for g in self.groups:
                cb.addItem(g.path(), g.id)
        self._pick_dir(self.eye_dir, saved.get("eye_dir"), EYE_DIR)
        self._pick_dir(self.mouth_dir, saved.get("mouth_dir"), MOUTH_DIR)
        self.fill_parts(self.eye_dir, (self.eye_half, self.eye_close), saved.get("eye"), (EYE_HALF, EYE_CLOSE))
        self.fill_parts(self.mouth_dir, (self.mouth_half, self.mouth_open), saved.get("mouth"),
                        (MOUTH_HALF, MOUTH_OPEN))
        self.eye_dir.currentIndexChanged.connect(
            lambda *_: (self.fill_parts(self.eye_dir, (self.eye_half, self.eye_close), None, (EYE_HALF, EYE_CLOSE)),
                        self.later.start()))
        self.mouth_dir.currentIndexChanged.connect(
            lambda *_: (self.fill_parts(self.mouth_dir, (self.mouth_half, self.mouth_open), None,
                                        (MOUTH_HALF, MOUTH_OPEN)), self.later.start()))
        for cb in (self.eye_half, self.eye_close, self.mouth_half, self.mouth_open):
            cb.currentIndexChanged.connect(lambda *_: self.later.start())

        # 見本は間引いた小さな絵で作る
        self.pstep = max(1, -(-max(psd.width, psd.height * 0.75) // 700))
        self._pms = {}
        self.t = 0.0
        self.later = QTimer(self)
        self.later.setSingleShot(True)
        self.later.setInterval(150)
        self.later.timeout.connect(self.rebuild)
        self.anim = QTimer(self)
        self.anim.setInterval(33)
        self.anim.timeout.connect(self.tick)
        self.rebuild()

    # ------------------------------------------------------------ レイヤーの木
    def _fill(self, g, parent_item):
        for L in reversed(g.children):          # 上のレイヤーを上に並べる
            it = QTreeWidgetItem(parent_item)
            mark = "📁 " if L.group else ""
            it.setText(0, ("◉ " if L.radio else "") + mark + L.label + ("（いつも表示）" if L.forced else ""))
            it.setData(0, Qt.ItemDataRole.UserRole, L.id)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            if L.forced:      # いつも表示：チェックは外せない（中のレイヤーは選べるように、灰色にはしない）
                it.setForeground(0, Qt.GlobalColor.darkGray)
            self.items[L.id] = it
            if L.group:
                self._fill(L, it)
                it.setExpanded(True)
        self._sync_checks()

    def _sync_checks(self):
        self.tree.blockSignals(True)
        for i, it in self.items.items():
            on = self.state.get(i, True)
            it.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)

    def on_item(self, it, _col):
        L = self.psd.by_id(it.data(0, Qt.ItemDataRole.UserRole))
        if L is None:
            return
        on = it.checkState(0) == Qt.CheckState.Checked
        self.state = set_visible(self.psd.root, self.state, L, on)
        self._sync_checks()
        self.later.start()

    def reset(self):
        self.state = self.psd.default_state()
        self._sync_checks()
        self.later.start()

    # ------------------------------------------------------------ 目と口
    def _pick_dir(self, cb, saved_id, keys):
        if saved_id:
            i = cb.findData(saved_id)
            if i >= 0:
                cb.setCurrentIndex(i)
                return
        # 名前に「目」「口」があるフォルダ（「眉」「目線」などより、ちょうど「目」を先に）
        best, score = 0, 0
        for i in range(1, cb.count()):
            g = self.psd.by_id(cb.itemData(i))
            lab = g.label.lower()
            s = 0
            if lab in [k.lower() for k in keys]:
                s = 3
            elif _has(lab, [k.lower() for k in keys]):
                s = 2 if not _has(lab, ("眉", "まゆ", "brow")) else 0
            if s > score:
                best, score = i, s
        cb.setCurrentIndex(best)

    def fill_parts(self, dir_cb, part_cbs, saved_ids, keysets):
        g = self.psd.by_id(dir_cb.currentData() or -1)
        kids = []
        if g is not None:
            kids = [c for c in reversed(g.children) if c.radio] or list(reversed(g.children))
        for k, cb in enumerate(part_cbs):
            cb.blockSignals(True)
            cb.clear()
            cb.addItem("（使わない）", 0)
            for c in kids:
                cb.addItem(c.label, c.id)
            cb.blockSignals(False)
        if not kids:
            return
        now = next((c for c in kids if self.state.get(c.id)), None)     # 今の表示（ふだんの顔）
        used = {now.id} if now else set()
        # 大きい・閉じたほう（2 つめ）から先に選ぶ
        order = [1, 0]
        for k in order:
            cb = part_cbs[k]
            want = saved_ids[k] if saved_ids and len(saved_ids) > k else None
            if want:
                i = cb.findData(want)
                if i >= 0:
                    cb.setCurrentIndex(i)
                    used.add(want)
                    continue
            for key in keysets[k]:
                hit = next((c for c in kids if c.id not in used and key.lower() in c.label.lower()), None)
                if hit:
                    cb.setCurrentIndex(cb.findData(hit.id))
                    used.add(hit.id)
                    break

    def frame_states(self):
        """{(口, 目): 表示} の 9 とおり"""
        eh, ec = self.eye_half.currentData() or 0, self.eye_close.currentData() or 0
        mh, mo = self.mouth_half.currentData() or 0, self.mouth_open.currentData() or 0
        eyes = {0: 0, 1: eh or ec, 2: ec or eh}
        mouths = {0: 0, 1: mh or mo, 2: mo or mh}
        out = {}
        for m in range(3):
            for e in range(3):
                st = dict(self.state)
                for lid in (eyes[e], mouths[m]):
                    if lid:
                        L = self.psd.by_id(lid)
                        if L is not None:
                            st = set_visible(self.psd.root, st, L, True)
                out[(m, e)] = st
        return out

    # ------------------------------------------------------------ 見本
    def rebuild(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            states = self.frame_states()
            self.crop = self.psd.bbox(list(states.values()))
            cache = {}
            self._pms = {}
            for k, st in states.items():
                key = tuple(sorted(i for i, v in st.items() if v))
                if key not in cache:
                    img = self.psd.composite(st, self.crop, step=self.pstep)
                    cache[key] = QPixmap.fromImage(img).scaled(
                        320, 440, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                self._pms[k] = cache[key]
        except Exception as ex:  # noqa: BLE001
            self.preview.setText(f"重ねられませんでした：{ex}")
            self._pms = {}
        finally:
            QApplication.restoreOverrideCursor()
        if self._pms:
            self.tick()
            self.anim.start()

    def tick(self):
        self.t += 0.033
        phase = int(self.t * 30) % 60
        m = [0, 1, 2, 2, 1, 0][(phase // 3) % 6] if phase < 42 else 0
        e = blink_level(self.t, self.every.value() if self.blink.isChecked() else 0, "preview")
        pm = self._pms.get((m, e))
        if pm is not None:
            self.preview.setPixmap(pm)

    def accept_it(self):
        self.anim.stop()
        self.result = {
            "psd": self.psd.path,
            "state": {str(k): v for k, v in self.state.items()},
            "eye_dir": self.eye_dir.currentData() or 0,
            "mouth_dir": self.mouth_dir.currentData() or 0,
            "eye": [self.eye_half.currentData() or 0, self.eye_close.currentData() or 0],
            "mouth": [self.mouth_half.currentData() or 0, self.mouth_open.currentData() or 0],
        }
        self.accept()

    def done(self, r):
        self.anim.stop()
        self.later.stop()
        super().done(r)


def save_frames(psd, states, crop, out, progress=None):
    """9 枚の絵を保存する。ふだんの顔を 1 回だけ全部重ねて、ほかは変わる所（目・口のまわり）だけ重ね直す"""
    cx, cy, cw, ch = crop
    st0 = states[(0, 0)]
    base = psd.composite_array(st0, crop)
    done = {}
    for n, ((m, e), st) in enumerate(states.items(), 1):
        key = tuple(sorted(i for i, v in st.items() if v))
        f = os.path.join(out, f"m{m}_e{e}.png")
        if key in done:
            shutil.copyfile(done[key], f)
        else:
            img = base
            r = changed_rect(psd, st0, st)
            if r is not None:
                x0, y0 = max(r[0], cx), max(r[1], cy)
                x1, y1 = min(r[0] + r[2], cx + cw), min(r[1] + r[3], cy + ch)
                if x1 > x0 and y1 > y0:
                    img = base.copy()
                    img[y0 - cy:y1 - cy, x0 - cx:x1 - cx] = psd.composite_array(st, (x0, y0, x1 - x0, y1 - y0))
            if not _qimage(img).save(f, "PNG", 95):
                raise OSError(f"保存できませんでした：{f}")
            done[key] = f
        if progress:
            progress(n)


def is_psd(path):
    return bool(path) and path.lower().endswith(".psd")


def psd_tachie(parent, psd_path, saved=None, blink=True, blink_every=4.0):
    """PSD から立ち絵（口パク・まばたきつき）を作る。
    できたら {"path": ふだんの顔の PNG, "rig": {...}, "rig_dir": 9 枚の絵の場所, "blink", "blink_every"}、
    やめたら None"""
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        psd = Psd(psd_path)
    except PsdError as ex:
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(parent, "PSD の立ち絵", f"この PSD は読めませんでした：\n{ex}")
        return None
    except Exception as ex:  # noqa: BLE001
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(parent, "PSD の立ち絵", f"この PSD は読めませんでした：\n{ex}")
        return None
    QApplication.restoreOverrideCursor()
    saved = dict(saved or {})
    saved.setdefault("blink", blink)
    saved.setdefault("blink_every", blink_every)
    d = PsdTachieDialog(parent, psd, saved)
    if d.exec() != QDialog.DialogCode.Accepted:
        return None
    states = d.frame_states()
    crop = psd.bbox(list(states.values()))
    out = os.path.join(RIG_ROOT, uuid.uuid4().hex[:12])
    os.makedirs(out, exist_ok=True)
    prog = QProgressDialog("PSD から立ち絵を作っています…", None, 0, len(states), parent)
    prog.setWindowTitle("PSD の立ち絵")
    prog.setWindowModality(Qt.WindowModality.WindowModal)
    prog.setMinimumDuration(0)
    prog.setValue(0)
    QApplication.processEvents()
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        save_frames(psd, states, crop, out, lambda n: (prog.setValue(n), QApplication.processEvents()))
        name = os.path.splitext(os.path.basename(psd_path))[0] + ".png"
        base = os.path.join(out, name)
        shutil.copyfile(os.path.join(out, "m0_e0.png"), base)
    except Exception as ex:  # noqa: BLE001
        QMessageBox.warning(parent, "PSD の立ち絵", f"作れませんでした：\n{ex}")
        return None
    finally:
        QApplication.restoreOverrideCursor()
        prog.close()
    return {"path": base, "rig": d.result, "rig_dir": out,
            "blink": d.blink.isChecked(), "blink_every": d.every.value()}


def expand_psd(parent, files):
    """選んだファイルのうち PSD は、PSD の画面で立ち絵にする → (画像のファイル, {画像: 口パク・まばたき})"""
    out, rigs = [], {}
    for f in files:
        if not is_psd(f):
            out.append(f)
            continue
        r = psd_tachie(parent, f)
        if r is None:
            continue
        p = r.pop("path")
        out.append(p)
        rigs[p] = r
    return out, rigs
