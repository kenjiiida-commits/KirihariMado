"""きき窓（条文・判例の読み上げソフト）が書き出したフォルダから、勉強用の動画を組み立てる

フォルダの中身：
  音声.mp3     … 読み上げ（完成済み。VOICEVOX は呼び直さない）
  台本.txt     … 1 行目は「#」の説明行。2 行目から「話者<TAB>文<TAB>開始秒<TAB>終了秒」
  字幕.srt     … 台本.txt が無いときの代わり（話者は分からない）
  概要欄.txt   … YouTube の概要欄の文（クレジット入り）

画面は 4 段：
  上        … 条の見出し（次の条まで出しっぱなし）
  その下    … 判例の名前と日付（次の判例まで）
  左の中ほど … 「問題」「結論」「キーワード」「説明」のどこを読んでいるか
  下        … 今読んでいる 1 文
"""
from __future__ import annotations

import os
import re

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout)

from .media import probe
from .model import Bgm, Chapter, Clip, Project, Telop, Voice

KANSUJI = "〇一二三四五六七八九十百千"
RE_ARTICLE = re.compile(rf"^第[{KANSUJI}]+条(の[{KANSUJI}]+)*[、。\s]")
RE_ERA_DATE = re.compile(r"(明治|大正|昭和|平成|令和)(元|\d+)年\d+月\d+日")
RE_COURT = re.compile(r"(最高裁|大審院|高等裁判所|高裁|地方裁判所|地裁|簡易裁判所|家庭裁判所)")

LABELS = {"関連判例": "#ffffff", "準用先": "#d7b8ff", "問題": "#8fd0ff", "結論": "#ff9e94", "キーワード": "#ffe27a",
          "説明": "#b9f6ca", "条文": "#ffffff"}
HEAD_OUTLINE = "#2e8b3a"     # 条の見出し（ずんだもん）
BODY_OUTLINE = "#2f5fae"     # 判例の文（青山龍星など）
KEYWORD_COLOR = "#ffe27a"
DEFAULT_BG = "#1d2a44"

APP_DATA = os.path.expanduser("~/.local/share/kirihari-mado/kiki")


# ---------------------------------------------------------------- 読み込み
def _strip(t: str) -> str:
    return t.strip().rstrip("。．.").strip()


def read_rows(folder: str) -> list[tuple[str, str, float, float]]:
    """[(話者, 文, 開始秒, 終了秒)]。台本.txt が無ければ 字幕.srt から（話者は空）"""
    p = os.path.join(folder, "台本.txt")
    rows = []
    if os.path.exists(p):
        with open(p, encoding="utf-8-sig") as f:
            for line in f:
                line = line.rstrip("\r\n")
                if not line.strip() or line.startswith("#"):
                    continue
                cols = line.split("\t")
                if len(cols) < 4:
                    continue
                try:
                    s, e = float(cols[2]), float(cols[3])
                except ValueError:
                    continue
                rows.append((cols[0].strip(), cols[1].strip(), s, e))
        return rows
    p = os.path.join(folder, "字幕.srt")
    if os.path.exists(p):
        from .media import parse_srt
        for it in parse_srt(p):
            rows.append(("", it[2].replace("\n", ""), it[0], it[1]))
    return rows


def read_text(folder: str, name: str) -> str:
    p = os.path.join(folder, name)
    try:
        with open(p, encoding="utf-8-sig") as f:
            return f.read().strip()
    except OSError:
        return ""


def check_folder(folder: str) -> tuple[bool, str]:
    """(使えるか, 説明)"""
    if not os.path.isfile(os.path.join(folder, "音声.mp3")):
        return False, "このフォルダに「音声.mp3」がありません。きき窓で書き出したフォルダを選んでください。"
    if not (os.path.isfile(os.path.join(folder, "台本.txt")) or os.path.isfile(os.path.join(folder, "字幕.srt"))):
        return False, "このフォルダに「台本.txt」も「字幕.srt」もありません。"
    return True, ""


# ---------------------------------------------------------------- 組み立て
def _court_line(t: str) -> str:
    return _strip(t).replace("、", "　")


def _short_date(t: str) -> str:
    m = RE_ERA_DATE.search(t)
    return m.group(0) if m else ""


SPEAKER_OUTLINES = [BODY_OUTLINE, "#7a4bb5", "#b5563a", "#3a8f8f"]


def build_telops(rows, W=1920, H=1080, subtitle="関連判例"):
    """4 段のテロップと、チャプター [(秒, 題)] を作る"""
    telops: list[Telop] = []
    chapters: list[tuple[float, str]] = []
    if not rows:
        return telops, chapters
    end_all = rows[-1][3]
    art_idx = [i for i, r in enumerate(rows) if RE_ARTICLE.match(r[1])]
    head_spk = rows[art_idx[0]][0] if art_idx else (rows[0][0] if rows else "")

    # ---- はじめの題（最初の条まで）----
    first_art = rows[art_idx[0]][2] if art_idx else None
    title_rows = [r for r in rows if first_art is not None and r[3] <= first_art + 0.01]
    if title_rows:
        lines = [_strip(r[1]) for r in title_rows]
        head = lines[0]
        rest = "　".join(lines[1:])
        telops.append(Telop(text=head + ("\n" + rest if rest else ""), start=0.0, end=first_art,
                            position="center", size=72, color="#ffffff", outline=HEAD_OUTLINE, dy=-0.06))
        if subtitle:
            telops.append(Telop(text=subtitle, start=title_rows[0][2], end=first_art, position="center",
                                size=48, color=LABELS["キーワード"], outline="#000000", dy=0.12))
        chapters.append((0.0, "はじめに"))
    skip = {id(r) for r in title_rows}

    # ---- 区切りを見つける ----
    def next_time(i, pred):
        for j in range(i + 1, len(rows)):
            if pred(rows[j]):
                return rows[j][2]
        return end_all

    is_art = lambda r: bool(RE_ARTICLE.match(r[1]))            # noqa: E731
    is_case = lambda r: _strip(r[1]) == "関連判例"              # noqa: E731
    is_label = lambda r: _strip(r[1]) in LABELS                 # noqa: E731

    outlines = {head_spk: HEAD_OUTLINE}
    for r in rows:
        if r[0] not in outlines:
            outlines[r[0]] = SPEAKER_OUTLINES[(len(outlines) - 1) % len(SPEAKER_OUTLINES)]

    pending_art = None          # 条のすぐあとの判例は、条と一緒に 1 つのチャプターにする
    section = ""
    i = 0
    while i < len(rows):
        r = rows[i]
        spk, text, s, e = r
        if id(r) in skip:
            i += 1
            continue
        if is_art(r):
            t_end = next_time(i, is_art)
            head = _strip(text).replace("、", "　", 1)
            telops.append(Telop(text=head, start=s, end=t_end, position="top", align="left", size=50,
                                color="#ffffff", outline=HEAD_OUTLINE, box=True))
            if pending_art is not None:          # 判例の無かった前の条
                chapters.append(pending_art)
            pending_art = (s, head)
            section = ""
            if i + 1 < len(rows) and not (is_label(rows[i + 1]) or is_art(rows[i + 1])):
                section = "条文"
                telops.append(Telop(text="条文", start=rows[i + 1][2],
                                    end=next_time(i, lambda x: is_label(x) or is_art(x)), position="top",
                                    align="left", size=44, color=LABELS["条文"], outline="#000000", box=True,
                                    dy=0.33))
            i += 1
            continue
        if is_label(r):
            lab = _strip(text)
            section = lab
            t_end = next_time(i, lambda x: is_label(x) or is_art(x))
            telops.append(Telop(text=lab, start=s, end=t_end, position="top", align="left", size=44,
                                color=LABELS.get(lab, "#ffffff"), outline="#000000", box=True, dy=0.33))
            if lab == "準用先" and i + 1 < len(rows) and re.match(rf"^第[{KANSUJI}]+条", rows[i + 1][1]):
                tgt = _strip(rows[i + 1][1])
                skip.add(id(rows[i + 1]))
                telops.append(Telop(text="準用先　" + tgt, start=s, end=t_end, position="top", align="left",
                                    size=40, color="#ffffff", outline=outlines.get(rows[i + 1][0], BODY_OUTLINE),
                                    box=True, dy=0.125))
            if lab == "関連判例":
                # 次の行が判例の名前、その次が裁判所と日付
                name, court, k = "", "", i + 1
                if k < len(rows) and not (is_label(rows[k]) or is_art(rows[k])):
                    name = _strip(rows[k][1])
                    skip.add(id(rows[k]))
                    k += 1
                    if k < len(rows) and RE_COURT.search(rows[k][1]) and RE_ERA_DATE.search(rows[k][1]):
                        court = _court_line(rows[k][1])
                        skip.add(id(rows[k]))
                if name:
                    c_end = next_time(i, lambda x: is_case(x) or is_art(x))
                    telops.append(Telop(text=name + ("\n" + court if court else ""), start=s, end=c_end,
                                        position="top", align="left", size=40, color="#ffffff",
                                        outline=BODY_OUTLINE, box=True, dy=0.125))
                    date = _short_date(court)
                    ch = f"{name}（{date}）" if date else name
                    if pending_art is not None:
                        chapters.append((pending_art[0], f"{pending_art[1]}｜{ch}"))
                        pending_art = None
                    else:
                        chapters.append((s, ch))
            i += 1
            continue
        # ---- ふつうの文：下に 1 文ずつ ----
        color = KEYWORD_COLOR if section == "キーワード" else "#ffffff"
        telops.append(Telop(text=_strip(text) if section == "キーワード" else text.strip(),
                            start=s, end=max(e, s + 0.3), position="bottom", size=50, color=color,
                            outline=outlines.get(spk, BODY_OUTLINE), box=True, dy=-0.02))
        i += 1
    # 判例の無い条だけが残ったとき
    if pending_art is not None:
        chapters.append(pending_art)

    # 短すぎるチャプター（10 秒未満）は前とまとめる
    chapters.sort()
    merged: list[tuple[float, str]] = []
    for k, (t, title) in enumerate(chapters):
        nxt = chapters[k + 1][0] if k + 1 < len(chapters) else end_all
        if merged and nxt - t < 10:
            continue
        merged.append((t, title))
    if len(merged) >= 2 and merged[1][0] - merged[0][0] < 10:   # 「はじめに」が短いときは次を 0:00 からに
        merged = [(0.0, merged[1][1])] + merged[2:]
    if merged and merged[0][0] > 0.5:
        merged.insert(0, (0.0, "はじめに"))
    return telops, merged


def solid_background(color: str, W: int, H: int) -> str:
    os.makedirs(APP_DATA, exist_ok=True)
    p = os.path.join(APP_DATA, f"bg_{color.lstrip('#')}_{W}x{H}.png")
    if not os.path.exists(p):
        img = QImage(W, H, QImage.Format.Format_RGB32)
        img.fill(QColor(color))
        img.save(p, "PNG")
    return p


def build_project(folder: str, bg_color: str = DEFAULT_BG, bg_image: str = "",
                  bgm_path: str = "", bgm_volume: float = 0.06, bgm_credit: str = "") -> Project:
    W, H = 1920, 1080
    audio = os.path.join(folder, "音声.mp3")
    dur = probe(audio)["duration"]
    rows = read_rows(folder)
    if dur <= 0 and rows:
        dur = rows[-1][3] + 0.5
    p = Project(width=W, height=H)
    bg = bg_image if bg_image and os.path.exists(bg_image) else solid_background(bg_color, W, H)
    p.clips.append(Clip(path=bg, kind="image", in_s=0.0, out_s=round(dur + 0.3, 3), src_duration=0.0))
    p.voices.append(Voice(path=audio, start=0.0, length=dur, text="（きき窓の読み上げ）"))
    desc0 = read_text(folder, "概要欄.txt")
    first = desc0.splitlines()[0].strip() if desc0 else ""
    sub = first.split("　")[-1].strip() if "　" in first else ""
    if not sub:
        sub = "関連判例" if any(_strip(r[1]) == "関連判例" for r in rows) else ""
    telops, chapters = build_telops(rows, W, H, subtitle=sub)
    # 音声より後ろのテロップは出さない（台本と音声がずれていたときの用心）
    end = dur + 0.3
    p.telops = [t for t in telops if t.start < end]
    for t in p.telops:
        t.end = min(t.end, end)
    chapters = [c for c in chapters if c[0] < end - 10] or chapters[:1]
    p.chapters = [Chapter(t=t, title=title) for t, title in chapters]
    if bgm_path:
        p.bgm = Bgm(path=bgm_path, volume=bgm_volume, duck=False, fade_out=3.0, credit=bgm_credit)
    desc = read_text(folder, "概要欄.txt")
    title = desc.splitlines()[0].strip() if desc else os.path.basename(folder.rstrip("/"))
    p.script = "\n".join(f"{r[0]}：{r[1]}" for r in rows)
    p.post = {"title": title, "kiki_desc": desc, "kiki_folder": folder, "subject": title}
    return p


# ---------------------------------------------------------------- 画面
class KikiDialog(QDialog):
    """フォルダの中身を見せて、背景と BGM を選ぶ"""

    def __init__(self, parent, folder):
        super().__init__(parent)
        self.setWindowTitle("きき窓のフォルダから作る")
        self.resize(620, 560)
        self.folder = folder
        self.settings = QSettings("kirihari-mado", "kirihari-mado")
        self.bg_color = self.settings.value("kiki/bg_color", DEFAULT_BG)
        self.bg_image = self.settings.value("kiki/bg_image", "")
        if self.bg_image and not os.path.exists(self.bg_image):
            self.bg_image = ""
        lay = QVBoxLayout(self)

        rows = read_rows(folder)
        dur = probe(os.path.join(folder, "音声.mp3"))["duration"]
        spk = {}
        for r in rows:
            spk[r[0] or "（話者なし）"] = spk.get(r[0] or "（話者なし）", 0) + 1
        n_art = sum(1 for r in rows if RE_ARTICLE.match(r[1]))
        n_case = sum(1 for r in rows if _strip(r[1]) == "関連判例")
        info = QLabel(f"<b>{os.path.basename(folder.rstrip('/'))}</b><br>"
                      f"音声 {int(dur // 60)}分{int(dur % 60):02d}秒・{len(rows)} 文"
                      f"（{'・'.join(f'{k} {v}' for k, v in spk.items())}）<br>"
                      f"条 {n_art} 個・関連判例 {n_case} 件<br>"
                      "声はもうできているので、そのまま使います（VOICEVOX は呼び直しません）。")
        info.setWordWrap(True)
        lay.addWidget(info)
        if os.path.isfile(os.path.join(folder, "台本.txt")) is False:
            w = QLabel("⚠ 台本.txt が無いので、字幕.srt から作ります（話者ごとの色分けはできません）。")
            w.setWordWrap(True)
            lay.addWidget(w)

        form = QFormLayout()
        bgrow = QHBoxLayout()
        self.bg_kind = QComboBox()
        self.bg_kind.addItems(["無地", "絵を 1 枚置く"])
        self.bg_kind.setCurrentIndex(1 if self.bg_image else 0)
        self.bg_btn = QPushButton()
        self.bg_btn.clicked.connect(self.pick_bg)
        bgrow.addWidget(self.bg_kind)
        bgrow.addWidget(self.bg_btn, 1)
        self.bg_kind.currentIndexChanged.connect(self._bg_label)
        form.addRow("背景", bgrow)

        from . import bgmlib
        self.bgms = bgmlib.load()
        self.bgm = QComboBox()
        self.bgm.addItem("入れない", "")
        for e in self.bgms:
            self.bgm.addItem(f"{e.get('title') or e.get('orig')}（{e.get('mood') or e.get('site') or ''}）",
                             e["path"])
        last = self.settings.value("kiki/bgm", "")
        k = self.bgm.findData(last)
        self.bgm.setCurrentIndex(k if k >= 0 else 0)
        self.vol = QDoubleSpinBox()
        self.vol.setRange(0.01, 0.5)
        self.vol.setSingleStep(0.01)
        self.vol.setValue(float(self.settings.value("kiki/bgm_vol", 0.06)))
        brow = QHBoxLayout()
        brow.addWidget(self.bgm, 1)
        brow.addWidget(QLabel("音量"))
        brow.addWidget(self.vol)
        form.addRow("BGM", brow)
        if not self.bgms:
            form.addRow("", QLabel("（BGM を使うときは、先に「BGM」の「登録した曲」に入れてください）"))
        lay.addLayout(form)

        lay.addWidget(QLabel("概要欄（概要欄.txt）：書き出したあと「📝 投稿の準備」でも見られます"))
        self.desc = QPlainTextEdit(read_text(folder, "概要欄.txt") or "（概要欄.txt がありません）")
        self.desc.setReadOnly(True)
        lay.addWidget(self.desc, 1)
        note = QLabel("勉強用の動画は、YouTube では「非公開」か「限定公開」にする予定でしたね。"
                      "アップロードのときに公開範囲を確かめてください。")
        note.setWordWrap(True)
        lay.addWidget(note)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("この内容で作る")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._bg_label()

    def _bg_label(self):
        if self.bg_kind.currentIndex() == 0:
            self.bg_btn.setText(f"色を選ぶ（いまは {self.bg_color}）")
            self.bg_btn.setStyleSheet(f"QPushButton{{background:{self.bg_color}; color:white;}}")
        else:
            self.bg_btn.setStyleSheet("")
            self.bg_btn.setText(os.path.basename(self.bg_image) if self.bg_image else "絵を選ぶ…")

    def pick_bg(self):
        if self.bg_kind.currentIndex() == 0:
            c = QColorDialog.getColor(QColor(self.bg_color), self, "背景の色")
            if c.isValid():
                self.bg_color = c.name()
        else:
            start = os.path.dirname(self.bg_image) if self.bg_image else os.path.expanduser("~")
            f, _ = QFileDialog.getOpenFileName(self, "背景の絵を選ぶ（えがき窓の絵など）", start,
                                               "画像 (*.png *.jpg *.jpeg *.webp)")
            if f:
                self.bg_image = f
        self._bg_label()

    def options(self) -> dict:
        use_img = self.bg_kind.currentIndex() == 1 and bool(self.bg_image)
        bgm_path = self.bgm.currentData() or ""
        credit = ""
        if bgm_path:
            from .bgmlib import credit_for
            credit = credit_for(bgm_path)
        self.settings.setValue("kiki/bg_color", self.bg_color)
        self.settings.setValue("kiki/bg_image", self.bg_image if use_img else "")
        self.settings.setValue("kiki/bgm", bgm_path)
        self.settings.setValue("kiki/bgm_vol", self.vol.value())
        return {"bg_color": self.bg_color, "bg_image": self.bg_image if use_img else "",
                "bgm_path": bgm_path, "bgm_volume": self.vol.value(), "bgm_credit": credit}


# ---------------------------------------------------------------- まとめて書き出す
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
_KNUM = {"〇": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def kanji_to_int(t: str) -> int:
    """「三十二」→ 32、「百十七」→ 117（千まで）"""
    n, cur = 0, 0
    for ch in t:
        if ch in _KNUM:
            cur = _KNUM[ch]
        elif ch in "十百千":
            n += (cur or 1) * {"十": 10, "百": 100, "千": 1000}[ch]
            cur = 0
    return n + cur


def _sort_key(name: str):
    nums = [kanji_to_int(m.group(1)) for m in re.finditer(rf"第([{KANSUJI}]+)[編章節款目]", name)]
    if not nums:
        m = re.search(r"\d+", name)
        nums = [int(m.group(0))] if m else [10 ** 6]
    return (nums, name)


def find_chapter_folders(parent: str) -> list[str]:
    """親フォルダの中の、きき窓で書き出したフォルダ（章の順）。親フォルダそのものが 1 つ分なら、それだけ"""
    if check_folder(parent)[0]:
        return [parent]
    out = []
    try:
        names = os.listdir(parent)
    except OSError:
        return []
    for n in names:
        p = os.path.join(parent, n)
        if os.path.isdir(p) and check_folder(p)[0]:
            out.append(p)
    return sorted(out, key=lambda p: _sort_key(os.path.basename(p)))


def parent_images(parent: str) -> list[str]:
    try:
        names = sorted(os.listdir(parent))
    except OSError:
        return []
    return [os.path.join(parent, n) for n in names if n.lower().endswith(IMG_EXT)]


def output_path(folder: str) -> str:
    return os.path.join(folder, os.path.basename(folder.rstrip("/")) + ".mp4")


def audio_seconds(folder: str) -> float:
    try:
        return float(probe(os.path.join(folder, "音声.mp3"))["duration"] or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def write_description(proj: Project, folder: str) -> str:
    """目次つきの概要欄を、MP4 の横に「概要欄_目次つき.txt」として置く"""
    from .post import description
    p = os.path.join(folder, "概要欄_目次つき.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write(description(proj, proj.post.get("title", "")) + "\n")
    return p


class KikiBatchDialog(QDialog):
    """親フォルダの中の章フォルダを並べて、まとめて書き出す設定をする"""

    def __init__(self, parent, root):
        super().__init__(parent)
        from PySide6.QtWidgets import QCheckBox, QListWidget, QListWidgetItem
        self.setWindowTitle("きき窓のフォルダをまとめて書き出す")
        self.resize(640, 620)
        self.root = root
        self.settings = QSettings("kirihari-mado", "kirihari-mado")
        lay = QVBoxLayout(self)
        self.folders = find_chapter_folders(root)
        self.images = parent_images(root)
        head = QLabel(f"<b>{os.path.basename(root.rstrip('/'))}</b> の中に、きき窓のフォルダが "
                      f"{len(self.folders)} 個あります。チェックしたものを、章ごとに 1 本ずつ書き出します。<br>"
                      "できた MP4 は、それぞれのフォルダの中に置きます（「概要欄_目次つき.txt」もいっしょに）。")
        head.setWordWrap(True)
        lay.addWidget(head)

        self.list = QListWidget()
        self.secs = {}
        for f in self.folders:
            sec = audio_seconds(f)
            self.secs[f] = sec
            done = os.path.exists(output_path(f))
            it = QListWidgetItem(f"{os.path.basename(f)}　（{int(sec // 60)}分{int(sec % 60):02d}秒）"
                                 + ("　✅ 書き出し済み" if done else ""))
            it.setData(Qt.ItemDataRole.UserRole, f)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked if done else Qt.CheckState.Checked)
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        b_all = QPushButton("全部えらぶ")
        b_none = QPushButton("全部はずす")
        b_all.clicked.connect(lambda: self._check_all(True))
        b_none.clicked.connect(lambda: self._check_all(False))
        row.addWidget(b_all)
        row.addWidget(b_none)
        row.addStretch(1)
        self.total = QLabel()
        row.addWidget(self.total)
        lay.addLayout(row)
        self.list.itemChanged.connect(lambda *_: self._update_total())

        form = QFormLayout()
        self.bg_mode = QComboBox()
        if self.images:
            self.bg_mode.addItem(f"このフォルダの絵を順番に使う（{len(self.images)} 枚）", "rotate")
        self.bg_mode.addItem("1 枚の絵をえらぶ", "one")
        self.bg_mode.addItem("無地", "solid")
        k = self.bg_mode.findData(self.settings.value("kiki/batch_bg", "rotate"))
        self.bg_mode.setCurrentIndex(k if k >= 0 else 0)
        self.bg_one = self.settings.value("kiki/bg_image", "")
        self.bg_color = self.settings.value("kiki/bg_color", DEFAULT_BG)
        self.bg_btn = QPushButton()
        self.bg_btn.clicked.connect(self._pick)
        self.bg_mode.currentIndexChanged.connect(self._bg_label)
        r2 = QHBoxLayout()
        r2.addWidget(self.bg_mode, 1)
        r2.addWidget(self.bg_btn)
        form.addRow("背景", r2)
        if self.images:
            form.addRow("", QLabel("　" + "、".join(os.path.basename(x) for x in self.images[:4])
                                   + ("…" if len(self.images) > 4 else "")))

        from . import bgmlib
        self.bgm = QComboBox()
        self.bgm.addItem("入れない", "")
        for e in bgmlib.load():
            self.bgm.addItem(f"{e.get('title') or e.get('orig')}（{e.get('mood') or e.get('site') or ''}）", e["path"])
        k = self.bgm.findData(self.settings.value("kiki/bgm", ""))
        self.bgm.setCurrentIndex(k if k >= 0 else 0)
        self.vol = QDoubleSpinBox()
        self.vol.setRange(0.01, 0.5)
        self.vol.setSingleStep(0.01)
        self.vol.setValue(float(self.settings.value("kiki/bgm_vol", 0.06)))
        r3 = QHBoxLayout()
        r3.addWidget(self.bgm, 1)
        r3.addWidget(QLabel("音量"))
        r3.addWidget(self.vol)
        form.addRow("BGM", r3)
        lay.addLayout(form)
        note = QLabel("書き出しには時間がかかります（目安：動画の長さの 1/3〜1 倍くらい）。途中で「中止」もできます。\n"
                      "勉強用の動画は、YouTube では「非公開」か「限定公開」にしてアップロードしてください。")
        note.setWordWrap(True)
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok = bb.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("まとめて書き出す")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._bg_label()
        self._update_total()

    def _check_all(self, on):
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def chosen(self) -> list[str]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]

    def _update_total(self):
        ch = self.chosen()
        sec = sum(self.secs.get(f, 0) for f in ch)
        self.total.setText(f"{len(ch)} 本・合計 {int(sec // 60)}分{int(sec % 60):02d}秒")
        self.ok.setEnabled(bool(ch))

    def _bg_label(self):
        mode = self.bg_mode.currentData()
        self.bg_btn.setVisible(mode != "rotate")
        self.bg_btn.setStyleSheet("")
        if mode == "one":
            self.bg_btn.setText(os.path.basename(self.bg_one) if self.bg_one else "絵を選ぶ…")
        elif mode == "solid":
            self.bg_btn.setText(f"色（{self.bg_color}）")
            self.bg_btn.setStyleSheet(f"QPushButton{{background:{self.bg_color}; color:white;}}")

    def _pick(self):
        if self.bg_mode.currentData() == "one":
            f, _ = QFileDialog.getOpenFileName(self, "背景の絵を選ぶ", os.path.dirname(self.bg_one) or self.root,
                                               "画像 (*.png *.jpg *.jpeg *.webp)")
            if f:
                self.bg_one = f
        else:
            c = QColorDialog.getColor(QColor(self.bg_color), self, "背景の色")
            if c.isValid():
                self.bg_color = c.name()
        self._bg_label()

    def jobs(self) -> list[dict]:
        """[{folder, out, opts}]"""
        mode = self.bg_mode.currentData()
        bgm_path = self.bgm.currentData() or ""
        credit = ""
        if bgm_path:
            from .bgmlib import credit_for
            credit = credit_for(bgm_path)
        self.settings.setValue("kiki/batch_bg", mode)
        self.settings.setValue("kiki/bgm", bgm_path)
        self.settings.setValue("kiki/bgm_vol", self.vol.value())
        self.settings.setValue("kiki/bg_color", self.bg_color)
        if mode == "one" and self.bg_one:
            self.settings.setValue("kiki/bg_image", self.bg_one)
        out = []
        for k, f in enumerate(self.chosen()):
            # 順番は、チェックした中ではなく全体での章の位置で決める（あとで 1 章だけ作り直しても同じ絵）
            pos = self.folders.index(f) if f in self.folders else k
            img = ""
            if mode == "rotate" and self.images:
                img = self.images[pos % len(self.images)]
            elif mode == "one":
                img = self.bg_one
            out.append({"folder": f, "out": output_path(f), "secs": self.secs.get(f, 0),
                        "opts": {"bg_color": self.bg_color, "bg_image": img, "bgm_path": bgm_path,
                                 "bgm_volume": self.vol.value(), "bgm_credit": credit}})
        return out
