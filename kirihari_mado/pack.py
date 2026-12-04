"""投稿パック：書き出した動画・サムネイル・タイトル・概要欄・チャプター・字幕を 1 つのフォルダにまとめる"""
from __future__ import annotations

import glob
import os
import shutil
import time

from .post import chapter_lines, description, srt_text

KAZARI_PICS = [os.path.join(os.path.expanduser("~"), d, "かざり窓") for d in ("ピクチャ", "Pictures", "画像")]

HOWTO = """YouTube Studio での上げ方
========================

1. YouTube Studio（https://studio.youtube.com）を開き、右上の「作成」→「動画をアップロード」
2. このフォルダの {video} を選ぶ
3. 「タイトル」に タイトル.txt の中身を貼る
4. 「説明」に 概要欄.txt の中身を貼る（チャプターも入っています）
5. 「サムネイル」で {thumb} を選ぶ
6. 「字幕」を付けるときは、「字幕」→「ファイルをアップロード」→「タイミングあり」で 字幕.srt を選ぶ
7. 「終了画面」を使うときは、動画の最後の 5〜20 秒に、おすすめ動画とチャンネル登録ボタンを置く

※ VOICEVOX・立ち絵・BGM のクレジットは、概要欄.txt に入っています。消さないでください。
"""


def find_thumb(proj, since):
    """使うサムネイル：きりはり窓で保存したもの → かざり窓で書き出した新しいもの"""
    p = proj.post.get("thumb_file", "")
    if p and os.path.exists(p):
        return p
    cands = []
    for d in KAZARI_PICS:
        for f in glob.glob(os.path.join(d, "*")):
            if f.lower().endswith((".png", ".jpg", ".jpeg")) and os.path.getmtime(f) >= since:
                cands.append(f)
    return max(cands, key=os.path.getmtime) if cands else ""


def make_pack(proj, video, title, post, thumb=""):
    """フォルダを作って中身をそろえる → フォルダのパス"""
    base = os.path.splitext(os.path.basename(video))[0]
    folder = os.path.join(os.path.dirname(video), f"{base}_投稿パック")
    os.makedirs(folder, exist_ok=True)
    # 動画（同じディスクなら場所をとらない「リンク」、だめならコピー）
    vdst = os.path.join(folder, os.path.basename(video))
    if not os.path.exists(vdst):
        try:
            os.link(video, vdst)
        except OSError:
            shutil.copy2(video, vdst)
    tname = ""
    if thumb and os.path.exists(thumb):
        tname = "サムネイル" + os.path.splitext(thumb)[1].lower()
        shutil.copy2(thumb, os.path.join(folder, tname))
        if os.path.getsize(thumb) > 2_000_000:         # YouTube のサムネイルは 2MB まで → JPG で小さく
            from PySide6.QtGui import QImage
            img = QImage(thumb)
            if not img.isNull():
                os.remove(os.path.join(folder, tname))
                tname = "サムネイル.jpg"
                out = os.path.join(folder, tname)
                for q in (90, 82, 72, 60):
                    img.save(out, "JPG", q)
                    if os.path.getsize(out) < 2_000_000:
                        break
    desc = (post.get("description") or "").strip() or description(proj, title, post)
    chap, _ = chapter_lines(proj)
    files = {
        "タイトル.txt": title.strip() + "\n",
        "概要欄.txt": desc + "\n",
        "チャプター.txt": (chap or "（チャプターはありません）") + "\n",
        "YouTubeへの上げ方.txt": HOWTO.format(video=os.path.basename(video),
                                           thumb=tname or "サムネイル画像（まだ入っていません）"),
    }
    srt = srt_text(proj)
    if srt.strip():
        files["字幕.srt"] = srt
    for name, text in files.items():
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write(text)
    return folder, bool(tname)
