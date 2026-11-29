"""書き出し：テロップ画像を作り、ffmpeg のコマンドを組み立てる"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QPainter,
                           QPainterPath, QPen)

from .analysis import open_intervals
from .model import Project, Telop

FONT_FAMILIES = ["Noto Sans CJK JP", "Noto Sans JP", "IPAexGothic", "TakaoPGothic", "Sans Serif"]


def _font(px: int) -> QFont:
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPixelSize(max(8, px))
    f.setWeight(QFont.Weight.Black)
    return f


def _wrap(text: str, fm: QFontMetricsF, max_w: float) -> list[str]:
    lines = []
    for raw in text.split("\n"):
        cur = ""
        for ch in raw:
            if cur and fm.horizontalAdvance(cur + ch) > max_w:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        lines.append(cur)
    return lines or [""]


def render_telop(tp: Telop, W: int, H: int, out_png: str) -> tuple[int, int]:
    """テロップを透明 PNG にして保存。戻り値は動画の中での置き場所 (x, y)"""
    img, x, y = telop_image(tp, W, H)
    img.save(out_png, "PNG")
    return x, y


def telop_image(tp: Telop, W: int, H: int):
    """テロップの画像と置き場所 (QImage, x, y)"""
    scale = min(W, H) / 1080.0
    px = int(tp.size * scale)
    font = _font(px)
    fm = QFontMetricsF(font)
    lines = _wrap(tp.text, fm, W * 0.9)
    line_h = fm.height() * 1.1
    stroke = max(2.0, px * 0.14)
    pad = stroke + (px * 0.35 if tp.box else 0)
    text_w = max([fm.horizontalAdvance(l) for l in lines] + [1])
    img_w = int(text_w + pad * 2) + 2
    img_h = int(line_h * len(lines) + pad * 2) + 2

    img = QImage(img_w, img_h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    if tp.box:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        p.drawRoundedRect(QRectF(0, 0, img_w, img_h), px * 0.3, px * 0.3)

    path = QPainterPath()
    for i, line in enumerate(lines):
        lw = fm.horizontalAdvance(line)
        x = (img_w - lw) / 2
        y = pad + line_h * i + fm.ascent()
        path.addText(QPointF(x, y), font, line)
    pen = QPen(QColor(tp.outline), stroke * 2)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.strokePath(path, pen)
    p.fillPath(path, QColor(tp.color))
    p.end()

    x = (W - img_w) // 2
    margin = int(H * 0.06)
    if tp.position == "top":
        y = margin
    elif tp.position == "center":
        y = (H - img_h) // 2
    else:
        y = H - margin - img_h
    return img, x, max(0, y)


def _f(v: float) -> str:
    return f"{max(0.0, v):.3f}"


def build_command(proj: Project, out_path: str, workdir: str,
                  preview: bool = False) -> tuple[list[str], float]:
    """ffmpeg のコマンドと動画全体の長さを返す"""
    W, H, FPS = proj.width, proj.height, proj.fps
    if preview:  # プレビューは小さく速く
        s = 480 / max(W, H) if max(W, H) > 480 else 1
        W, H = int(W * s) // 2 * 2, int(H * s) // 2 * 2
    total = max(0.5, proj.total_length())

    args: list[str] = ["ffmpeg", "-hide_banner", "-y"]
    fc: list[str] = []
    n_in = 0
    AFMT = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"

    # ---- 映像トラック（素材を順番につなぐ）----
    pairs = []
    for i, c in enumerate(proj.clips):
        L = c.length
        if c.kind == "image":
            args += ["-loop", "1", "-framerate", str(FPS), "-t", _f(L), "-i", c.path]
        else:
            args += ["-ss", _f(c.in_s), "-t", _f(L), "-i", c.path]
        idx = n_in
        n_in += 1
        fc.append(
            f"[{idx}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={FPS},format=yuv420p,"
            f"tpad=stop_mode=clone:stop_duration=1,trim=duration={_f(L)},setpts=PTS-STARTPTS[v{i}]"
        )
        if c.kind == "video" and c.has_audio:
            fc.append(f"[{idx}:a]{AFMT},volume={c.volume:.2f},apad,atrim=duration={_f(L)},asetpts=PTS-STARTPTS[a{i}]")
        else:
            fc.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={_f(L)}[a{i}]")
        pairs.append(f"[v{i}][a{i}]")

    vlen = proj.video_length()
    if pairs:
        fc.append(f"{''.join(pairs)}concat=n={len(pairs)}:v=1:a=1[vc][ac]")
    else:
        vlen = total
        fc.append(f"color=c=black:s={W}x{H}:r={FPS}:d={_f(total)},format=yuv420p[vc]")
        fc.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={_f(total)}[ac]")
    extra = total - vlen
    if extra > 0.01:  # 声やテロップが動画より長いときは最後の絵をのばす
        fc.append(f"[vc]tpad=stop_mode=clone:stop_duration={_f(extra)}[vb]")
        fc.append(f"[ac]apad=whole_dur={_f(total)}[ab]")
    else:
        fc.append("[vc]null[vb]")
        fc.append("[ac]anull[ab]")

    cur = "vb"

    # ---- 立ち絵（口パク）----
    ch = proj.chara
    if ch.path and os.path.exists(ch.path):
        img = QImage(ch.path)
        if not img.isNull() and img.height() > 0:
            ch_h = max(2, int(H * ch.size) // 2 * 2)
            ch_w = max(2, int(img.width() * ch_h / img.height()) // 2 * 2)
            mx = int(W * 0.02)
            cx = {"left": mx, "center": (W - ch_w) // 2}.get(ch.position, W - ch_w - mx)
            cy = H - ch_h
            flip = ",hflip" if ch.flip else ""
            spans = open_intervals(proj) if proj.voices else []
            expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in spans) or "0"
            args += ["-loop", "1", "-framerate", str(FPS), "-t", _f(total), "-i", ch.path]
            ic = n_in
            n_in += 1
            fc.append(f"[{ic}:v]scale={ch_w}:{ch_h}{flip},format=rgba[chc]")
            has_open = ch.path_open and os.path.exists(ch.path_open)
            if has_open:
                fc.append(f"[{cur}][chc]overlay={cx}:{cy}[vch]")
                cur = "vch"
                if spans:
                    args += ["-loop", "1", "-framerate", str(FPS), "-t", _f(total), "-i", ch.path_open]
                    io = n_in
                    n_in += 1
                    fc.append(f"[{io}:v]scale={ch_w}:{ch_h}{flip},format=rgba[cho]")
                    fc.append(f"[{cur}][cho]overlay={cx}:{cy}:enable='{expr}'[vch2]")
                    cur = "vch2"
            else:  # 画像 1 枚：しゃべっている間ぴょこぴょこ
                bob = max(2, int(H * 0.015))
                fc.append(f"[{cur}][chc]overlay=x={cx}:y='{cy}-{bob}*gt({expr},0)':eval=frame[vch]")
                cur = "vch"

    # ---- テロップ ----
    for k, tp in enumerate(proj.telops):
        if not tp.text.strip() or tp.end <= tp.start:
            continue
        png = os.path.join(workdir, f"telop_{k:03d}.png")
        x, y = render_telop(tp, W, H, png)
        args += ["-loop", "1", "-framerate", str(FPS), "-t", _f(total), "-i", png]
        idx = n_in
        n_in += 1
        nxt = f"vt{k}"
        fc.append(f"[{cur}][{idx}:v]overlay={x}:{y}:enable='between(t,{_f(tp.start)},{_f(tp.end)})'[{nxt}]")
        cur = nxt
    fc.append(f"[{cur}]format=yuv420p[vout]")

    # ---- 声 ----
    mix = ["[ab]"]
    voice_labels = []
    for k, v in enumerate(proj.voices):
        args += ["-i", v.path]
        idx = n_in
        n_in += 1
        ms = int(round(v.start * 1000))
        fc.append(f"[{idx}:a]{AFMT},volume={v.volume:.2f},adelay={ms}:all=1[vo{k}]")
        voice_labels.append(f"[vo{k}]")
    has_voice = bool(voice_labels)
    duck = has_voice and proj.bgm.path and proj.bgm.duck
    if has_voice:
        fc.append(f"{''.join(voice_labels)}amix=inputs={len(voice_labels)}:normalize=0:duration=longest[vmix0]")
        if duck:
            fc.append("[vmix0]asplit=2[vmix][vside]")
        else:
            fc.append("[vmix0]anull[vmix]")
        mix.append("[vmix]")

    # ---- BGM ----
    if proj.bgm.path:
        args += ["-stream_loop", "-1", "-i", proj.bgm.path]
        idx = n_in
        n_in += 1
        fade = min(proj.bgm.fade_out, total)
        chain = f"[{idx}:a]{AFMT},volume={proj.bgm.volume:.3f},atrim=duration={_f(total)}"
        if fade > 0:
            chain += f",afade=t=out:st={_f(total - fade)}:d={_f(fade)}"
        if duck:
            fc.append(chain + "[bgm0]")
            fc.append("[bgm0][vside]sidechaincompress=threshold=0.015:ratio=6:attack=30:release=500[bgm]")
        else:
            fc.append(chain + "[bgm]")
        mix.append("[bgm]")

    if len(mix) > 1:
        fc.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,alimiter=limit=0.95[aout]")
    else:
        fc.append("[ab]anull[aout]")

    script = os.path.join(workdir, "filter.txt")
    with open(script, "w", encoding="utf-8") as f:
        f.write(";\n".join(fc))

    args += ["-filter_complex_script", script, "-map", "[vout]", "-map", "[aout]",
             "-t", _f(total), "-r", str(FPS),
             "-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if preview:
        args += ["-preset", "ultrafast", "-crf", "30", "-c:a", "aac", "-b:a", "96k"]
    else:
        args += ["-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "192k",
                 "-movflags", "+faststart"]
    args += ["-progress", "pipe:1", "-nostats", out_path]
    return args, total
