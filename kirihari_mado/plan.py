"""Claude と相談して作る：相談用 zip を作る／編集指示ファイル（編集指示.json）で組み立てる"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import zipfile

from PySide6.QtCore import QObject, QSettings, Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import (QApplication, QFileDialog, QMessageBox, QProgressDialog)

from .busy import run as busy_run
from .media import AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, ext, fmt_time, probe
from .model import CAST_COLORS, Cast, Chapter, Clip, Overlay, Telop, Voice

PLAN_NAME = "編集指示.json"

# ---------------------------------------------------------------------
# Claude 向けの説明書（相談用 zip に入れる）
# ---------------------------------------------------------------------
CLAUDE_README = """# きりはり窓：編集の相談（Claude さんへ）

このzipは、Ubuntu 用の動画編集ソフト「きりはり窓」で作った**相談用のファイル**です。
持ち主は、この素材でYouTube動画（ずんだもんなどの VOICEVOX の声で話す解説動画）を作りたいと考えています。

## 入っているもの
- `素材一覧.json` … 素材のファイル名・長さ・大きさ（**ファイル名は元のファイルと同じ**）
- `小さい版/` … 動画を小さく軽くしたもの（中身の確認用。時間は元の動画と同じ）
- `一覧画像/` … 動画の中身を数秒おきに並べた画像（左上の数字がその場面の時刻）

## お願いしたいこと
1. 持ち主と相談しながら、動画の構成と台本を考えてください。
2. 決まったら、下の形式で **`編集指示.json`** を作って渡してください（ファイルとしてダウンロードできる形が助かります）。
3. 持ち主がそれを「きりはり窓」で読み込むと、VOICEVOX で声を作り、その通りに編集されます。

## 編集指示.json の形式

```json
{
  "format": "kirihari-plan",
  "version": 1,
  "title": "動画のタイトル",
  "video_size": "横長",
  "casts": [
    {"name": "ずんだもん", "voice": "ずんだもん（ノーマル）"},
    {"name": "めたん", "voice": "四国めたん（ノーマル）"}
  ],
  "bgm": {"file": "bgm.mp3", "volume": 0.15},
  "scenes": [
    {
      "title": "はじめに",
      "lines": [
        "ずんだもん：こんにちは、ずんだもんなのだ！",
        "めたん：今日は画面録画を使って説明するわ。"
      ],
      "video": [{"file": "タイトル.png"}],
      "sounds": [{"name": "ポン", "at": 0.0}]
    },
    {
      "title": "設定画面を開く",
      "lines": [
        "ずんだもん：まずは右上のボタンを押すのだ。",
        "めたん：すると設定の画面が開くのよ。"
      ],
      "video": [
        {"file": "録画1.mp4", "from": 12.5, "to": 40.0, "cut_still": true,
         "zoom": [{"from": 15.0, "to": 19.0, "x": 0.85, "y": 0.1, "scale": 1.8}]}
      ],
      "telops": [{"text": "ここを押す！", "from": 1.0, "to": 4.0, "position": "top"}],
      "sounds": [{"name": "ピコン", "line": 1}]
    }
  ]
}
```

### 項目の説明
- `video_size` … `"横長"`（1920×1080）か `"縦長"`（1080×1920、ショート）
- `casts` … 話す人。`name` は台本の「名前：」と同じにする。`voice` は VOICEVOX の「キャラ名（スタイル名）」。
  省略すると名前から自動で選ぶ。`color`・`outline`（テロップの文字色・ふち色、"#rrggbb"）も書ける。
  立ち絵の置き場所は `position`（"left" / "right" / "center"）、`size`（画面の高さに対する割合、例 0.6）、
  `dx`・`dy`（画面の幅・高さに対する割合でずらす。dx は＋で右、dy は＋で下。例 dy: 0.15 で少し下げる）。
  画面録画の大事なところ（左のメニューなど）に立ち絵がかぶらないようにすると見やすい。
- 場面の `telops` … 場面の始めからの秒（`from`・`to`）で出す文字。`position`・`size`・`color`・`outline`・`box`（true で半透明の帯）が書ける。
  声を入れずに字幕だけの動画にするときは、`lines` を書かずに `duration` と `telops` だけ書く。
- 声が映像に収まらない場面は、自動で話す速さを上げ（1.2 倍まで）、それでも足りなければ映像をゆっくり（0.75 倍まで）にする。
  したくないときは、いちばん上に `"fit": false` を書く。
- `post` … 投稿の準備に入れておく内容（省略可）。`subject`（紹介するもの）、`catch`（一言でいうと）、
  `url`（ダウンロード先）、`hashtags`（空白区切り）。いちばん上の `title` は動画のタイトルの案として入る。
- 映像の `volume`（0〜1）… 書くと、声があっても映像の音を残す（書かないと、声がある場面では映像の音は消える）。
  ゲーム実況などで映像の音を生かすときは、各映像に `"volume": 0.6` などを書き、いちばん上に `"keep_video_sound": true` を書くと、
  声が出ている間だけ映像の音が自動で小さくなる。
- `line_telop` … セリフのテロップの見た目（省略可）。`position`（"top" / "center" / "bottom"）、`size`（標準 64）、
  `box`（true で半透明の帯を敷く）。録画の下に字幕などが入っているときは `"position": "top"` にするとぶつからない。
- `素材一覧.json` には、素材のほかに、きりはり窓に登録してあるもの（「登録した立ち絵」「登録したBGM」「効果音」
  「VOICEVOXの声」「いつもの設定」）も入っている。立ち絵の見た目は `立ち絵一覧.jpg`（番号つき）で見られる。
  キャラは、登録した立ち絵の「キャラ名」と同じ名前にすると、その絵が自動で付く。同じキャラに絵が何枚かあるときは、
  `casts` に `"image": "絵の名前"`（または一覧の番号）を書くと、その絵を使う。声は「VOICEVOXの声」の名前から選ぶ。
  「いつもの設定」があれば、そのキャラの場所・大きさ・BGM に合わせると、ほかの動画とそろう。
- **表情**：セリフを「ずんだもん（おどろき）：セリフ」と書くと、そのセリフから、登録した立ち絵の中で
  「絵の名前」に「おどろき」が入っている同じキャラの絵になる（次にそのキャラが話すまで続く。かっこなしの行でふだんの絵にもどる）。
  `casts` に `"faces": {"おどろき": "絵の名前" か 番号}` を書くと、どの絵を使うかを決められる。
  かっこの中が VOICEVOX の声の種類（「ささやき」「なみだめ」など）なら、そのセリフだけ声もその種類になる。
- `focus` … いちばん上に `"focus": true` を書くと、話していないキャラを少し暗くして、話し始めにぴょこっと跳ねさせる（掛け合い向き）。
- `at` … 場面に `"at": [0.0, 6.2, 15.4]` のように書くと、セリフをその時刻（場面の始まりからの秒）に置く
  （`lines` と同じ順。映像のその瞬間に合わせたいとき。前のセリフと重なるときは後ろにずれる）。
- zip に `台本/` フォルダがあれば、それは録画を作ったときの台本（そらみ窓など）。
  `自動で作った編集指示.json` があれば、きりはり窓が台本と録画の声の位置から機械的に作ったもの
  （セリフの時刻と場面の区切りは正確）。これをもとに、セリフを掛け合いらしく直したり、表情・BGM を足したりして仕上げてよい。
- `scene_titles` … いちばん上に `true`（または `{"position": "top", "align": "left", "size": 44}`）を書くと、
  各場面の `title` を左上に「場所の名前」として出す（ツアー・旅行・解説の動画向き）。
  場面に `"place": "表示する文字"` を書くと、その文字にする（`"place": false` でその場面は出さない）。
- `bgm` … 素材の中の音楽ファイル、または `素材一覧.json` の「登録したBGM」の `file`（省略可）。
  雰囲気が合う曲を選んでください。`volume` は 0〜1（声の間は自動で小さくなる）
  - 場面に `"bgm": {"file": "曲", "volume": 0.12}` を書くと、その場面から曲が切り替わる（ふわっとつながる）。
    `"bgm": "なし"` で、その場面から音楽を止める。
- `scenes` … 場面の並び。各場面の `title` は YouTube のチャプター（目次）になる。
  - `lines` … セリフ。「名前：セリフ」。名前を省くと前の行と同じ人。1行が長すぎないように（40字くらいまで）。
    空文字 `""` を入れると少し長い間（ま）になる。
    セリフの長さ（声の長さ）がそのまま場面の長さになる。
  - `duration` … セリフがない場面の長さ（秒）。セリフがある場面では「最低の長さ」になる。
  - `video` … この場面で映す素材を上から順に。場面の長さに足りなければ最後の絵で止まり、長ければ途中で切る。
    - `file` … 素材一覧.json のファイル名
    - `from` / `to` … 動画のどこからどこまで使うか（**元の動画の時刻**、秒）。省略すると全部。
    - `cut_still` … `true` にすると、その範囲の中で画面が止まっている所を自動で切る
    - `auto_zoom` … `true` にすると、画面の一部だけが動いている所を自動でズーム
    - `zoom` … 手動のズーム。`from`/`to` は**元の動画の時刻**。`x`/`y` は大きくしたい所の中心
      （画面の左上が 0,0、右下が 1,1）、`scale` は倍率（1.2〜3）
    - 画像は `duration`（秒）を書くとその長さだけ映す（書かなければ残りの時間ぜんぶ）
  - `telops` … セリフ以外の文字（セリフのテロップは自動で付く）。`from`/`to` は**場面の始まりからの秒**。
    `position` は `"top"` / `"center"` / `"bottom"`、`size`（文字の大きさ、標準 64）・`color` も書ける。
  - `sounds` … 効果音。`name` は入っている効果音（`ピコン` `ドン` `キラーン` `ブッブー` `シュッ` `ポン`）か、
    素材の中の音のファイル名。`at`（場面の始まりからの秒）か `line`（何行目のセリフの始まりか、1 から）。
    `volume` は 0〜1。

### 作るときのコツ
- 一覧画像の時刻を見て、録画の `from` / `to` や `zoom` の時刻を決めてください。
- 画面録画の音は、声とぶつからないよう自動で消えます。
- JSON として正しい形にしてください（最後の要素の後ろにカンマを付けない、など）。
"""


# ---------------------------------------------------------------------
# 相談用 zip を作る
# ---------------------------------------------------------------------
def contact_sheets(path, dur, outdir, base, per_sheet=16, cols=4):
    """動画の中身を並べた一覧画像（時刻つき）"""
    n_total = int(min(48, max(8, dur / 3)))
    step = dur / n_total
    tmp = os.path.join(outdir, "_frames")
    os.makedirs(tmp, exist_ok=True)
    frames = []
    for k in range(n_total):
        t = min(dur - 0.05, k * step)
        f = os.path.join(tmp, f"{k:03d}.jpg")
        busy_run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                        "-vf", "scale=480:-2", f], capture_output=True)
        if os.path.exists(f):
            frames.append((t, QImage(f)))
    outs = []
    font = QFont()
    font.setPixelSize(22)
    font.setBold(True)
    for s in range(0, len(frames), per_sheet):
        chunk = frames[s:s + per_sheet]
        if not chunk:
            break
        tw, th = 480, chunk[0][1].height() or 270
        rows = (len(chunk) + cols - 1) // cols
        sheet = QImage(cols * tw, rows * th, QImage.Format.Format_RGB32)
        sheet.fill(QColor("#000"))
        p = QPainter(sheet)
        p.setFont(font)
        for i, (t, img) in enumerate(chunk):
            x, y = (i % cols) * tw, (i // cols) * th
            p.drawImage(x, y, img)
            label = f"{t:.1f}秒"
            p.fillRect(x, y, 120, 32, QColor(0, 0, 0, 180))
            p.setPen(QColor("#ffeb3b"))
            p.drawText(x + 8, y + 24, label)
        p.end()
        out = os.path.join(outdir, f"{base}_{s // per_sheet + 1}.jpg")
        sheet.save(out, "JPG", 80)
        outs.append(out)
    shutil.rmtree(tmp, ignore_errors=True)
    return outs


def available_assets(work):
    """きりはり窓に登録してある立ち絵・BGM・効果音・VOICEVOX の声・いつもの設定（Claude が台本を作るときに使う）"""
    out = {}
    # 登録した BGM
    from .bgmlib import load as bgm_load
    out["登録したBGM"] = [{"曲名": e["title"], "file": e.get("orig") or os.path.basename(e["path"]),
                          "作曲者": e.get("artist", ""), "サイト": e.get("site", ""), "雰囲気": e.get("mood", ""),
                          "長さ": e.get("duration", 0)} for e in bgm_load()]
    # 登録した立ち絵（見た目は「立ち絵一覧.jpg」）
    from . import library
    items = library.load()
    out["登録した立ち絵"] = [{"番号": i + 1, "キャラ名": e.get("chara", ""), "絵の名前": e.get("label", ""),
                            "口パク": (("目と口パク（PSDから）" if (e.get("rig") or {}).get("psd") else "目と口パク（1枚の絵から）")
                                     if e.get("rig_dir") else
                                     "口を開けた絵あり" if e.get("path_open") else "なし（ぴょこぴょこ動く）")}
                           for i, e in enumerate(items)]
    if items:
        try:
            sheet = tachie_sheet(items)
            sheet.save(os.path.join(work, "立ち絵一覧.jpg"), "JPG", 85)
        except Exception:  # noqa: BLE001
            pass
    # 効果音
    se_dir = os.path.join(os.path.expanduser("~/.local/share/kirihari-mado"), "se")
    builtin = ["ピコン", "ドン", "キラーン", "ブッブー", "シュッ", "ポン"]
    own = []
    try:
        own = sorted(os.path.splitext(n)[0] for n in os.listdir(se_dir)
                     if os.path.splitext(n)[0] not in builtin and ext(n) in AUDIO_EXT)
    except OSError:
        pass
    out["効果音"] = builtin + own
    # VOICEVOX の声（つながっていれば）
    try:
        from .voicevox import speakers
        out["VOICEVOXの声"] = [s[0] for s in speakers()]
    except Exception:  # noqa: BLE001
        out["VOICEVOXの声"] = "（VOICEVOX が起動していなかったので分かりません）"
    # いつもの設定
    try:
        from . import template
        d = template.load()
        if d:
            out["いつもの設定"] = {"キャラ": [{"name": c.get("name"), "position": c.get("position"),
                                            "size": c.get("size"), "dx": c.get("dx"), "dy": c.get("dy")}
                                           for c in d.get("casts", [])],
                               "BGM": os.path.basename((d.get("bgm") or {}).get("path", "")),
                               "セリフのテロップ": d.get("telop"), "動画の形": f"{d.get('width')}x{d.get('height')}"}
    except Exception:  # noqa: BLE001
        pass
    return out


def tachie_sheet(items, cell_w=200, cell_h=300, cols=6, band=60):
    """登録した立ち絵を、番号とキャラ名つきで 1 枚に並べる"""
    from PySide6.QtGui import QColor, QFont, QPainter
    rows = (len(items) + cols - 1) // cols
    W, H = cell_w * min(cols, len(items)), (cell_h + band) * rows
    sheet = QImage(W, H, QImage.Format.Format_RGB32)
    sheet.fill(QColor("#c8d8c8"))
    p = QPainter(sheet)
    f = QFont()
    f.setPixelSize(15)
    f.setBold(True)
    p.setFont(f)
    for i, e in enumerate(items):
        x, y = (i % cols) * cell_w, (i // cols) * (cell_h + band)
        img = QImage(e["path"])
        if not img.isNull():
            s = img.scaled(cell_w - 10, cell_h - 10, Qt.AspectRatioMode.KeepAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
            p.drawImage(x + (cell_w - s.width()) // 2, y + 5 + (cell_h - 10 - s.height()), s)
        p.fillRect(x, y + cell_h, cell_w, band, QColor("#222"))
        p.setPen(QColor("#fff"))
        p.drawText(x + 6, y + cell_h + 4, cell_w - 12, band - 6, Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap,
                   f"{i + 1}. {e.get('label') or e.get('chara')}")
    p.end()
    return sheet


def save_plan(plan, path):
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(plan, fp, ensure_ascii=False, indent=1)


def make_consult_zip(files, out_zip, progress=lambda s: None, extras=None):
    """extras：{zip の中の名前: ファイル}（台本・自動で作った編集指示など、そのまま入れる）"""
    work = out_zip + "_work"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(os.path.join(work, "小さい版"))
    os.makedirs(os.path.join(work, "一覧画像"))
    manifest = []
    for i, f in enumerate(files):
        name = os.path.basename(f)
        progress(f"{i + 1} / {len(files)}：{name}")
        e = ext(f)
        item = {"file": name}
        if e in IMAGE_EXT:
            img = QImage(f)
            item.update(kind="画像", width=img.width(), height=img.height())
            small = img.scaled(960, 960, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            small.save(os.path.join(work, "小さい版", os.path.splitext(name)[0] + ".jpg"), "JPG", 85)
        elif e in VIDEO_EXT:
            info = probe(f)
            dur = info["duration"]
            img_w = img_h = 0
            try:
                o = busy_run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                    "stream=width,height", "-of", "csv=p=0", f], capture_output=True, text=True).stdout
                img_w, img_h = [int(x) for x in o.strip().split(",")[:2]]
            except Exception:
                pass
            item.update(kind="動画", duration=round(dur, 2), width=img_w, height=img_h, has_audio=info["has_audio"])
            proxy = os.path.join(work, "小さい版", os.path.splitext(name)[0] + ".mp4")
            busy_run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-i", f, "-vf", "scale=640:-2,fps=10",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "32", "-c:a", "aac", "-ac", "1",
                            "-b:a", "32k", proxy], capture_output=True)
            sheets = contact_sheets(f, dur, os.path.join(work, "一覧画像"), os.path.splitext(name)[0])
            item["一覧画像"] = [os.path.basename(s) for s in sheets]
        elif e in AUDIO_EXT:
            item.update(kind="音", duration=round(probe(f)["duration"], 2))
        else:
            continue
        manifest.append(item)
    progress("登録した立ち絵・BGM・声を調べています…")
    extra = available_assets(work)
    with open(os.path.join(work, "素材一覧.json"), "w", encoding="utf-8") as fp:
        json.dump(dict({"app": "kirihari-mado", "素材": manifest}, **extra), fp, ensure_ascii=False, indent=2)
    with open(os.path.join(work, "CLAUDE_README.md"), "w", encoding="utf-8") as fp:
        fp.write(CLAUDE_README)
    for arc, src in (extras or {}).items():
        dst = os.path.join(work, arc)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, names in os.walk(work):
            for n in names:
                full = os.path.join(root, n)
                z.write(full, os.path.relpath(full, work))
    shutil.rmtree(work, ignore_errors=True)
    return manifest


def extract_zip(path, dest_root):
    """素材の zip を展開してフォルダを返す"""
    dest = os.path.join(dest_root, os.path.splitext(os.path.basename(path))[0])
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            name = info.filename
            try:   # 日本語名が文字化けしている zip（Windows で作ったもの）
                if not info.flag_bits & 0x800:
                    name = name.encode("cp437").decode("cp932")
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass
            if name.endswith("/") or ".." in name.split("/"):
                continue
            target = os.path.join(dest, name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    return dest


# ---------------------------------------------------------------------
# 編集指示ファイルの読み込み
# ---------------------------------------------------------------------
class PlanError(Exception):
    pass


def load_plan(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        raise PlanError(f"ファイルを開けませんでした：{e}")
    # ```json … ``` で囲まれていても読めるように
    if "```" in text:
        a = text.find("{")
        b = text.rfind("}")
        text = text[a:b + 1]
    try:
        plan = json.loads(text)
    except json.JSONDecodeError as e:
        raise PlanError(f"JSON の形が正しくありません（{e.lineno} 行目 {e.colno} 文字目あたり）。\n"
                        f"Claude に「JSON として正しい形で作り直して」と頼んでください。")
    if not isinstance(plan, dict) or not plan.get("scenes"):
        raise PlanError("「scenes」（場面の並び）が見つかりません。きりはり窓の編集指示ファイルではないようです。")
    return plan


def index_files(roots):
    """フォルダの中のファイルを「ファイル名 → 場所」で引けるように"""
    idx = {}
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for d, dirs, names in os.walk(root):
            dirs[:] = [x for x in dirs if x not in ("小さい版", "一覧画像")]   # 相談用の小さい版は使わない
            for n in names:
                idx.setdefault(n, os.path.join(d, n))
                idx.setdefault(n.lower(), os.path.join(d, n))
    return idx


def needed_files(plan):
    out = []
    for sc in plan.get("scenes", []):
        for v in sc.get("video", []):
            if v.get("file"):
                out.append(v["file"])
        for s in sc.get("sounds", []):
            n = s.get("name") or s.get("file")
            if n and "." in n:
                out.append(n)
    if (plan.get("bgm") or {}).get("file"):
        out.append(plan["bgm"]["file"])
    return list(dict.fromkeys(out))


def plan_lines(plan):
    """[(場面番号, 名前, セリフ, 前に空きがあるか, 表情)]
    「ずんだもん（おどろき）：」と書くと、名前は「ずんだもん」、表情は「おどろき」"""
    from .looks import split_face
    from .voicevox import _NAME_RE
    casts = plan.get("casts") or []
    cur = casts[0]["name"] if casts else "ずんだもん"
    face = ""
    out = []
    for si, sc in enumerate(plan["scenes"]):
        blank = 0
        for raw in sc.get("lines", []) or []:
            line = (raw or "").strip()
            if not line:
                blank += 1
                continue
            m = _NAME_RE.match(line)
            if m:
                cur, line = m.group(1), m.group(2).strip()
                cur, face = split_face(cur)
            line = line.strip("「」 ")
            if line:
                out.append((si, cur, line, blank, face))
            blank = 0
    return out


def script_text(plan):
    parts = []
    for sc in plan["scenes"]:
        parts.append(f"# {sc.get('title', '')}".rstrip())
        parts += [l for l in sc.get("lines", []) or []]
        parts.append("")
    return "\n".join(parts)


MAX_TALK_SPEED = 1.2     # 声は 1.2 倍まで速くする
MIN_VIDEO_SPEED = 0.75   # 映像は 0.75 倍までゆっくりにする（それでも足りなければ最後の絵で止める）


def faster_wav(path, f):
    """声のファイルを f 倍の速さにした新しいファイルを作る（声の高さはそのまま）"""
    out = os.path.splitext(path)[0] + f"_x{f:.2f}.wav"
    if os.path.exists(out):
        return out
    try:
        r = busy_run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", path,
                      "-af", f"atempo={f:.4f}", out], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return out if r.returncode == 0 and os.path.exists(out) else None


class PlanBuilder(QObject):
    """編集指示から、声を作ってタイムラインを組み立てる"""
    done = Signal(str)          # 結果の文（空なら中止）

    def __init__(self, win, plan, files):
        super().__init__(win)
        self.win = win
        self.plan = plan
        self.files = files      # ファイル名 -> 場所
        self.settings = QSettings("kirihari-mado", "kirihari-mado")

    def find(self, name):
        if not name:
            return None
        p = self.files.get(name) or self.files.get(name.lower())
        if not p:   # 登録した BGM（ファイル名か曲名）からも探す
            from .bgmlib import entry_for
            e = entry_for(name)
            p = e["path"] if e else None
        return p

    # ---- 1. 声 ----
    def start(self):
        from .voicevox import SynthWorker, speakers
        lines = plan_lines(self.plan)
        self.lines = lines
        if not lines:
            self.build({})
            return
        try:
            styles = speakers()
        except Exception:
            r = QMessageBox.question(self.win, "編集指示", "VOICEVOX につながりません。\n\n"
                                     "VOICEVOX を起動してから「再試行」を押してください。\n"
                                     "「無視」を押すと、声なし（テロップだけ）で組み立てます。",
                                     QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Ignore |
                                     QMessageBox.StandardButton.Cancel)
            if r == QMessageBox.StandardButton.Retry:
                self.start()
            elif r == QMessageBox.StandardButton.Ignore:
                self.build({})
            else:
                self.done.emit("")
            return
        self.styles = styles
        by_label = {s[0]: s[1] for s in styles}
        sid = {}
        for c in self.plan.get("casts") or []:
            v = (c.get("voice") or "").replace("(", "（").replace(")", "）")
            if v in by_label:
                sid[c["name"]] = by_label[v]
        for _, name, *_ in lines:
            if name in sid:
                continue
            ex = self.win.proj.cast_by_name(name)
            if ex is not None and ex.style_id >= 0:
                sid[name] = ex.style_id
                continue
            cands = [s for s in styles if s[2] == name] or [s for s in styles if name in s[2] or s[2] in name]
            normal = [s for s in cands if s[3] == "ノーマル"]
            sid[name] = (normal or cands or styles)[0][1]
        self.sid = sid
        from .looks import face_style
        jobs = [(k, name, text, face_style(styles, sid[name], face) or sid[name])
                for k, (_, name, text, _, face) in enumerate(lines)]
        self.prog = QProgressDialog("声を作っています…", "中止", 0, len(jobs), self.win)
        self.prog.setWindowTitle("編集指示から作る")
        self.prog.setWindowModality(Qt.WindowModality.WindowModal)
        self.prog.setMinimumDuration(0)
        self.thread = QThread(self)
        self.worker = SynthWorker(jobs, self.win.voice_dir(), float(self.settings.value("script/speed", 1.1)))
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self._prog)
        self.worker.finished.connect(self._synth_done)
        self.prog.canceled.connect(lambda: setattr(self.worker, "stop", True))
        self.thread.start()

    def _prog(self, n, total, label):
        self.prog.setLabelText(f"声を作っています…（{n + 1} / {total}）\n{label}")
        self.prog.setValue(n)

    def _synth_done(self, done, err):
        self.thread.quit()
        self.thread.wait()
        self.prog.reset()
        if err and not done:
            QMessageBox.warning(self.win, "編集指示", err)
            self.done.emit("")
            return
        self.build({k: (path, L) for k, path, L in done})

    # ---- 2. 組み立て ----
    def build(self, voices):
        from .auto import freeze_keep, last_frame, motion_regions, zoom_x
        win, plan = self.win, self.plan
        P = win.proj
        prog = QProgressDialog("組み立てています…", None, 0, 0, win)
        prog.setWindowTitle("編集指示から作る")
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        prog.show()

        def step(t):
            prog.setLabelText(t)
            QApplication.processEvents()

        # セリフのテロップの見た目（編集指示の line_telop）
        lt = plan.get("line_telop") if isinstance(plan.get("line_telop"), dict) else {}

        def line_style(tp):
            if lt.get("position") in ("top", "center", "bottom"):
                tp.position = lt["position"]
            if isinstance(lt.get("size"), (int, float)):
                tp.size = int(lt["size"])
            if isinstance(lt.get("box"), bool):
                tp.box = lt["box"]

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            win.push_undo()
            P.clips, P.voices, P.telops, P.chapters, P.overlays = [], [], [], [], []
            P.bgm.parts = []
            from .looks import add_face, find_entry
            if "focus" in plan:      # 話している人を目立たせる
                P.focus = bool(plan.get("focus"))
            # 場面の名前を、場所のテロップとして出す
            st_ = plan.get("scene_titles")
            st_ = ({} if st_ is True else st_) if isinstance(st_, (bool, dict)) and st_ else None
            # セリフの表情：casts の faces（{"おどろき": "絵の名前" か 番号}）
            P.script = script_text(plan)
            if "keep_video_sound" in plan:      # 映像の音（ゲームの音など）を残す
                P.duck_clips = bool(plan.get("keep_video_sound"))
            # 投稿の準備（タイトル・紹介するもの・ダウンロード先）
            if isinstance(plan.get("title"), str) and plan["title"].strip():
                P.post["title"] = plan["title"].strip()
            if isinstance(plan.get("post"), dict):
                for k in ("subject", "catch", "url", "hashtags", "title"):
                    if isinstance(plan["post"].get(k), str):
                        P.post[k] = plan["post"][k]
            if str(plan.get("video_size", "横長")).startswith("縦"):
                P.width, P.height = 1080, 1920
            elif plan.get("video_size"):
                P.width, P.height = 1920, 1080
            # キャスト
            labels = {s[1]: s[0] for s in getattr(self, "styles", [])}
            from . import library as _lib
            lib_items = _lib.load()
            face_map = {c["name"]: dict(c.get("faces") or {}) for c in plan.get("casts") or []
                        if isinstance(c, dict) and isinstance(c.get("faces"), dict)}
            for c in plan.get("casts") or []:
                cast = P.cast_by_name(c["name"]) or win._new_cast(c["name"])
                cast.faces = {}
                want = c.get("image")      # 登録した立ち絵の「絵の名前」か「番号」で選ぶ
                if want not in (None, ""):
                    hit = None
                    if isinstance(want, int) or (isinstance(want, str) and want.isdigit()):
                        k = int(want) - 1
                        hit = lib_items[k] if 0 <= k < len(lib_items) else None
                    else:
                        hit = next((e for e in lib_items if e.get("label") == want), None) or \
                            next((e for e in lib_items if want in (e.get("label") or "")), None)
                    if hit:
                        win._apply_entry(cast, hit)
                if c["name"] in getattr(self, "sid", {}):
                    cast.style_id = self.sid[c["name"]]
                    cast.style_label = labels.get(cast.style_id, "")
                if c.get("color"):
                    cast.color = c["color"]
                if c.get("outline"):
                    cast.outline = c["outline"]
                if c.get("position") in ("left", "right", "center"):
                    cast.position = c["position"]
                for key in ("size", "dx", "dy"):
                    if isinstance(c.get(key), (int, float)):
                        setattr(cast, key, float(c[key]))
            for _, name, *_ in self.lines:
                if P.cast_by_name(name) is None:
                    cast = win._new_cast(name)
                    if name in getattr(self, "sid", {}):
                        cast.style_id = self.sid[name]
                        cast.style_label = labels.get(cast.style_id, "")
            gap = float(self.settings.value("script/gap", 0.3))
            blank = float(self.settings.value("script/blank", 0.8))
            fit = bool(plan.get("fit", True)) and self.settings.value("plan/fit", True, type=bool)
            self.fitted = {"talk": 0, "video": 0}
            se = win.builtin_sounds()
            work = os.path.join(os.path.expanduser("~/.local/share/kirihari-mado"), "auto")
            os.makedirs(work, exist_ok=True)
            missing = []
            t = 0.0
            k_line = 0
            keeps = {}
            for si, sc in enumerate(plan["scenes"]):
                step(f"場面 {si + 1} / {len(plan['scenes'])}：{sc.get('title', '')}")
                s0 = t
                if sc.get("title"):
                    P.chapters.append(Chapter(t=round(s0, 2), title=str(sc["title"])))
                items = sc.get("video") or []
                natural = 0.0
                only_video = 0.0
                for it in items:
                    p_ = self.find(it.get("file", ""))
                    if not p_:
                        continue
                    if ext(p_) in IMAGE_EXT:
                        natural += float(it.get("duration", 3.0))
                    else:
                        d = probe(p_)["duration"]
                        x = max(0.0, min(float(it.get("to", d)), d) - float(it.get("from", 0.0)))
                        natural += x
                        only_video += x
                # 声が映像に収まらないときの自動調整：①話す速さを少し上げる ②映像を少しゆっくりにする
                vsp = 1.0
                ks = [k for k in range(k_line, len(self.lines)) if self.lines[k][0] == si]
                ats = sc.get("at") if isinstance(sc.get("at"), list) else None   # セリフの時刻（場面の始まりから）
                if fit and ks and not ats and only_video > 0.5 and abs(natural - only_video) < 0.01:
                    def talk_len():
                        tl = 0.0
                        for k in ks:
                            tl += (voices[k][1] if k in voices else max(1.5, len(self.lines[k][2]) * 0.15)) + gap
                            if self.lines[k][3] and k != ks[0]:
                                tl += blank * self.lines[k][3]
                        return tl - gap + 0.5
                    tl = talk_len()
                    if tl > natural + 0.3:
                        f = min(MAX_TALK_SPEED, tl / natural)
                        if f > 1.03:
                            for k in ks:
                                if k in voices:
                                    fp = faster_wav(voices[k][0], f)
                                    if fp:
                                        voices[k] = (fp, voices[k][1] / f)
                            self.fitted["talk"] += 1
                        tl = talk_len()
                        if tl > natural + 0.3:
                            vsp = max(MIN_VIDEO_SPEED, natural / tl)
                            self.fitted["video"] += 1
                line_starts = []
                cur = s0
                first = True
                j_in = 0
                while k_line < len(self.lines) and self.lines[k_line][0] == si:
                    _, name, text, bl, face = self.lines[k_line]
                    if bl and not first:
                        cur += blank * bl
                    if ats and j_in < len(ats):      # 時刻の決まったセリフ（前のセリフと重ならないように）
                        try:
                            cur = max(cur if not first else s0, s0 + float(ats[j_in]))
                        except (TypeError, ValueError):
                            pass
                    j_in += 1
                    if k_line in voices:
                        path, L = voices[k_line]
                        v = Voice(path, start=round(cur, 2), length=L, text=text, cast=name)
                        if face:     # 表情：登録した立ち絵から
                            c_ = P.cast_by_name(name)
                            if c_ is not None:
                                v.face = add_face(c_, find_entry(c_, face, lib_items,
                                                                 face_map.get(name, {}).get(face)))
                        P.voices.append(v)
                        lt_ = win._telop_for_voice(v)
                        line_style(lt_)
                        line_starts.append(cur)
                        cur = v.end + gap
                    else:   # 声なし：文字数から長さを決めてテロップだけ
                        L = max(1.5, len(text) * 0.15)
                        c = P.cast_by_name(name)
                        P.telops.append(Telop(text=text, start=round(cur, 2), end=round(cur + L, 2),
                                              **dict(win._telop_style(), **({"color": c.color, "outline": c.outline}
                                                                            if c else {}))))
                        line_style(P.telops[-1])
                        line_starts.append(cur)
                        cur += L + gap
                    first = False
                    k_line += 1
                talk_end = (cur - gap + 0.5) if line_starts else s0
                # 映像
                natural = natural / vsp
                s1 = max(talk_end, s0 + float(sc.get("duration", 0) or 0) / vsp)
                if not line_starts and not sc.get("duration"):
                    s1 = s0 + max(1.0, natural)
                need = s1 - s0
                vt = s0
                for n_it, it in enumerate(items):
                    if need <= 0.05:
                        break
                    name = it.get("file", "")
                    p_ = self.find(name)
                    if not p_:
                        missing.append(name)
                        continue
                    last_item = n_it == len(items) - 1
                    if ext(p_) in IMAGE_EXT:
                        L = need if (last_item or "duration" not in it) else min(need, float(it["duration"]))
                        P.clips.append(Clip(p_, kind="image", in_s=0, out_s=round(L, 3)))
                        vt += L
                        need -= L
                        continue
                    info = probe(p_)
                    dur = info["duration"]
                    a = max(0.0, float(it.get("from", 0.0)))
                    b = min(dur, float(it.get("to", dur)))
                    if b - a < 0.1:
                        continue
                    key = (p_, a, b, bool(it.get("cut_still")))
                    if key not in keeps:
                        segs = freeze_keep(p_, a, b - a) if it.get("cut_still") else [(0.0, b - a)]
                        keeps[key] = [(a + x, a + y) for x, y in segs]
                    # budget・need はタイムラインの秒、x・y・take は元の動画の秒（vsp 倍で進む）
                    budget = need if last_item else min(need, sum(y - x for x, y in keeps[key]) / vsp)
                    used = []
                    for x, y in keeps[key]:
                        if budget <= 0.05:
                            break
                        take = min(y - x, budget * vsp)
                        if take < 0.1:
                            continue
                        P.clips.append(Clip(p_, kind="video", in_s=round(x, 3), out_s=round(x + take, 3),
                                            src_duration=dur, has_audio=info["has_audio"],
                                            volume=float(it["volume"]) if isinstance(it.get("volume"), (int, float))
                                            else (0.0 if P.voices or line_starts else 1.0),
                                            speed=round(vsp, 3)))
                        used.append((x, x + take, vt))
                        vt += take / vsp
                        budget -= take / vsp
                        need -= take / vsp
                    # 手動ズーム（元の動画の時刻 → タイムラインの時刻）
                    for z in it.get("zoom", []) or []:
                        zf, zt = float(z.get("from", a)), float(z.get("to", b))
                        for ux, uy, ut in used:
                            s_, e_ = max(zf, ux), min(zt, uy)
                            if e_ - s_ >= 0.3:
                                sc_ = float(z.get("scale", 1.8))
                                P.overlays.append(Overlay(kind="zoom", start=round(ut + (s_ - ux) / vsp, 2),
                                                          end=round(ut + (e_ - ux) / vsp, 2),
                                                          x=zoom_x(float(z.get("x", 0.5)), sc_),
                                                          y=zoom_x(float(z.get("y", 0.5)), sc_), zoom=sc_))
                    if it.get("auto_zoom"):
                        for ux, uy, ut in used:
                            for zs, ze, zx, zy, zz in motion_regions(p_, ux, uy - ux):
                                P.overlays.append(Overlay(kind="zoom", start=round(ut + zs / vsp, 2),
                                                          end=round(ut + ze / vsp, 2),
                                                          x=zx, y=zy, zoom=zz, auto=True))
                    if last_item and need > 0.05 and used:
                        png = os.path.join(work, f"hold_{int(time.time() * 1000)}_{len(P.clips)}.png")
                        if last_frame(p_, used[-1][1] - 0.1, png):
                            P.clips.append(Clip(png, kind="image", in_s=0, out_s=round(need, 3)))
                            # 最後までズームしていたら、止めた絵の間もそのままズームを続ける
                            for ov in P.overlays:
                                if ov.kind == "zoom" and abs(ov.end - vt) < 0.35:
                                    ov.end = round(vt + need, 2)
                            vt += need
                            need = 0
                if need > 0.05 and P.clips:   # 素材が足りない：最後の映像をのばす
                    last = P.clips[-1]
                    if last.kind == "image":
                        last.out_s += need
                    else:
                        png = os.path.join(work, f"hold_{int(time.time() * 1000)}_{len(P.clips)}.png")
                        if last_frame(last.path, last.out_s - 0.1, png):
                            P.clips.append(Clip(png, kind="image", in_s=0, out_s=round(need, 3)))
                # 場所のテロップ（場面の名前）
                place = sc.get("place", sc.get("title")) if st_ is not None else None
                if place and sc.get("place") is not False:
                    P.telops.append(Telop(text=str(place), start=round(s0, 2), end=round(s1, 2),
                                          position=st_.get("position", "top"), size=int(st_.get("size", 44)),
                                          color=st_.get("color", "#ffffff"), outline=st_.get("outline", "#000000"),
                                          box=bool(st_.get("box", True)), align=st_.get("align", "left")))
                # 場面ごとの BGM（切り替え）
                if "bgm" in sc:
                    sb = sc.get("bgm")
                    if sb in (None, False, "", "なし") or (isinstance(sb, dict) and sb.get("file") in (None, "", "なし")):
                        P.bgm.parts.append({"start": round(s0, 2), "path": "", "volume": 0.0, "credit": ""})
                    else:
                        fn = sb.get("file") if isinstance(sb, dict) else str(sb)
                        p_ = self.find(fn)
                        if p_:
                            from .bgmlib import credit_for
                            vol = sb.get("volume") if isinstance(sb, dict) else None
                            P.bgm.parts.append({"start": round(s0, 2), "path": p_,
                                                "volume": float(vol) if isinstance(vol, (int, float))
                                                else float((plan.get("bgm") or {}).get("volume", 0.15)),
                                                "credit": credit_for(p_)})
                        else:
                            missing.append(fn)
                # テロップ（セリフ以外）
                for tp in sc.get("telops", []) or []:
                    if not tp.get("text"):
                        continue
                    st = s0 + float(tp.get("from", 0.0))
                    en = s0 + float(tp.get("to", tp.get("from", 0.0) + 3.0))
                    P.telops.append(Telop(text=str(tp["text"]), start=round(st, 2), end=round(max(en, st + 0.3), 2),
                                          position=tp.get("position", "top"), size=int(tp.get("size", 64)),
                                          color=tp.get("color", "#ffe600"), outline=tp.get("outline", "#000000"),
                                          box=bool(tp.get("box", False))))
                # 効果音
                for sd in sc.get("sounds", []) or []:
                    nm = sd.get("name") or sd.get("file") or ""
                    path = se.get(nm) or self.find(nm)
                    if not path:
                        missing.append(nm)
                        continue
                    if "line" in sd and line_starts:
                        li = max(1, min(len(line_starts), int(sd["line"]))) - 1
                        st = line_starts[li]
                    else:
                        st = s0 + float(sd.get("at", 0.0))
                    L = probe(path)["duration"] or 0.5
                    P.overlays.append(Overlay(kind="sound", path=path, start=round(st, 2), end=round(st + L, 2),
                                              volume=float(sd.get("volume", 0.7))))
                t = s1
            # BGM
            bg = plan.get("bgm") or {}
            if bg.get("file"):
                p_ = self.find(bg["file"])
                if p_:
                    from .bgmlib import credit_for
                    P.bgm.path = p_
                    P.bgm.credit = credit_for(p_)
                    P.bgm.volume = float(bg.get("volume", 0.15))
                    P.bgm.duck = True
                else:
                    missing.append(bg["file"])
            elif not P.bgm.path and win._template_on():     # 指示に BGM がなければ、いつもの BGM
                from . import template
                template.apply_bgm(P, template.load())
            # 場面ごとの BGM：全体の曲がなければ、はじめに切り替える曲を全体の曲にする
            if P.bgm.parts and not bg.get("file"):
                first = next((x for x in P.bgm.parts if x.get("path")), None)
                if first and (not P.bgm.path or P.bgm.parts[0]["start"] < 0.05):
                    if P.bgm.parts[0]["start"] >= 0.05:      # はじめの場面は音なし
                        P.bgm.parts.insert(0, {"start": 0.0, "path": "", "volume": 0.0, "credit": ""})
                    P.bgm.path, P.bgm.credit = first["path"], first.get("credit", "")
                    P.bgm.volume, P.bgm.duck = first["volume"], True
            P.bgm.parts = [x for x in P.bgm.parts if x["start"] >= 0.05 or x.get("path") != P.bgm.path]
            P.telops.sort(key=lambda x: x.start)
            P.overlays.sort(key=lambda x: x.start)
        finally:
            QApplication.restoreOverrideCursor()
            prog.reset()
        win.engine.set_resolution(P.width, P.height)
        win.select("", -1)
        win.after_change()
        win.engine.seek(0)
        msg = (f"編集指示どおりに組み立てました！\n\n場面 {len(plan['scenes'])} 個・声 {len(P.voices)} 個・"
               f"映像 {len(P.clips)} 個（全体 {fmt_time(P.total_length())[:-3]}）")
        ft = getattr(self, "fitted", {})
        if ft.get("talk") or ft.get("video"):
            msg += ("\n\n声が映像に収まらない場面を、自動でそろえました"
                    f"（話す速さを上げた場面 {ft.get('talk', 0)} 個・映像をゆっくりにした場面 {ft.get('video', 0)} 個）。")
        if missing:
            msg += "\n\n⚠ 見つからなかったファイル：\n" + "\n".join(dict.fromkeys(missing))
        self.done.emit(msg)
