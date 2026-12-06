"""書き出し：テロップ画像を作り、ffmpeg のコマンドを組み立てる"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QPainter,
                           QPainterPath, QPen)

from .analysis import ENV_RATE, envelope_sync, lip_frames
from .looks import HOP_SIZE, Timeline, darken
from .rig import blink_level, frame_path, mouth_levels, rig_ok
from .model import Project, Telop

FONT_FAMILIES = ["Noto Sans CJK JP", "Noto Sans JP", "IPAexGothic", "TakaoPGothic", "Sans Serif"]


def _font(px: int) -> QFont:
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPixelSize(max(8, px))
    f.setWeight(QFont.Weight.Black)
    return f


KINSOKU = set("。、，．・！？!?」』）)】ー〜…ぁぃぅぇぉっゃゅょァィゥェォッャュョ")


def _wrap(text: str, fm: QFontMetricsF, max_w: float) -> list[str]:
    lines = []
    for raw in text.split("\n"):
        cur = ""
        for ch in raw:
            if cur and fm.horizontalAdvance(cur + ch) > max_w and ch not in KINSOKU:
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
    al = getattr(tp, "align", "center")
    if al == "left":
        x = int(W * 0.025)
    elif al == "right":
        x = W - img_w - int(W * 0.025)
    margin = int(H * 0.06)
    if tp.position == "top":
        y = margin
    elif tp.position == "center":
        y = (H - img_h) // 2
    else:
        y = H - margin - img_h
    x += int(W * getattr(tp, "dx", 0.0))
    y = max(0, y) + int(H * getattr(tp, "dy", 0.0))
    return img, x, y


def bgm_segments(proj, total):
    """BGM を [(始まり, 終わり, 曲, 音量)] に分ける（途中の切り替えを含む）"""
    b = proj.bgm
    marks = [(0.0, b.path, b.volume)]
    for p in sorted(getattr(b, "parts", None) or [], key=lambda x: float(x.get("start", 0))):
        st = max(0.0, float(p.get("start", 0)))
        vol = float(p["volume"]) if isinstance(p.get("volume"), (int, float)) else b.volume
        if st < 0.05:
            marks[0] = (0.0, p.get("path", ""), vol)
        else:
            marks.append((st, p.get("path", ""), vol))
    out = []
    for i, (st, path, vol) in enumerate(marks):
        en = marks[i + 1][0] if i + 1 < len(marks) else total
        en = min(en, total)
        if path and os.path.exists(path) and en - st > 0.2:
            out.append((st, en, path, vol))
    return out


def _f(v: float) -> str:
    return f"{max(0.0, v):.3f}"


def build_command(proj: Project, out_path: str, workdir: str,
                  preview: bool = False, gpu: dict | None = None) -> tuple[list[str], float]:
    """ffmpeg のコマンドと動画全体の長さを返す"""
    W, H, FPS = proj.width, proj.height, proj.fps
    if preview:  # プレビューは小さく速く
        s = 480 / max(W, H) if max(W, H) > 480 else 1
        W, H = int(W * s) // 2 * 2, int(H * s) // 2 * 2
    total = max(0.5, proj.total_length())

    args: list[str] = ["ffmpeg", "-hide_banner", "-y"]
    if gpu and gpu.get("kind") == "vaapi" and not preview:
        args += ["-vaapi_device", gpu["device"]]
    fc: list[str] = []
    n_in = 0

    def still(path, start, end, pre=""):
        """止まった絵（立ち絵・テロップ・画像）を、出ている間だけの映像にする。
        絵を読むのも大きさを変えるのも 1 回だけ（毎コマ読み直さないので速い）→ 入力の番号と、つなぐ式"""
        nonlocal n_in
        args.extend(["-framerate", str(FPS), "-i", path])
        idx = n_in
        n_in += 1
        # 少し早めに始める（小数の丸めで、最初のコマに間に合わず 1 コマ消えるのを防ぐ）
        start = max(0.0, start - 0.4 / FPS)
        nfr = max(1, int(round((end - start) * FPS)) + 2)
        return f"[{idx}:v]{pre}format=rgba,loop=loop={nfr - 1}:size=1:start=0,setpts=N/({FPS}*TB)+{start:.4f}/TB"

    AFMT = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"

    # ---- 映像トラック（素材を順番につなぐ）----
    pairs = []
    for i, c in enumerate(proj.clips):
        L = c.length
        sp = max(0.25, c.speed) if c.kind == "video" else 1.0
        if c.kind == "image":
            # 絵は 1 回だけ読んで大きさを合わせ、あとはくり返す（毎コマ読み直さない）
            args += ["-framerate", str(FPS), "-i", c.path]
            idx = n_in
            n_in += 1
            nfr = max(1, int(round(L * FPS)) + 1)
            fc.append(
                f"[{idx}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p,"
                f"loop=loop={nfr - 1}:size=1:start=0,setpts=N/({FPS}*TB),"
                f"trim=duration={_f(L)},setpts=PTS-STARTPTS[v{i}]"
            )
        else:
            args += ["-ss", _f(c.in_s), "-t", _f(c.out_s - c.in_s), "-i", c.path]
            idx = n_in
            n_in += 1
            slow = f"setpts=(PTS-STARTPTS)/{sp:.4f}," if abs(sp - 1) > 1e-3 else ""
            fc.append(
                f"[{idx}:v]{slow}scale={W}:{H}:force_original_aspect_ratio=decrease,"
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={FPS},format=yuv420p,"
                f"tpad=stop_mode=clone:stop_duration=1,trim=duration={_f(L)},setpts=PTS-STARTPTS[v{i}]"
            )
        if c.kind == "video" and c.has_audio:
            tempo = ""
            if abs(sp - 1) > 1e-3:      # 音も同じ速さに（atempo は 0.5〜2 ずつ）
                t, parts = sp, []
                while t < 0.5:
                    parts.append("atempo=0.5")
                    t /= 0.5
                while t > 2.0:
                    parts.append("atempo=2.0")
                    t /= 2.0
                parts.append(f"atempo={t:.4f}")
                tempo = ",".join(parts) + ","
            fc.append(f"[{idx}:a]{AFMT},{tempo}volume={c.volume:.2f},apad,atrim=duration={_f(L)},"
                      f"asetpts=PTS-STARTPTS[a{i}]")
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

    # ---- ズーム（画面の一部を大きく）----
    zooms = [o for o in proj.overlays if o.kind == "zoom" and o.end > o.start and o.zoom > 1.001]
    if zooms:
        def nest(items, default):
            e = default
            for cond, val in reversed(items):
                e = f"if({cond},{val},{e})"
            return e
        zs, xs, ys = [], [], []
        for o in zooms:
            cond = f"between(it,{o.start:.3f},{o.end:.3f})"
            ramp = f"min(1,min(it-{o.start:.3f},{o.end:.3f}-it)/0.35)"
            zs.append((cond, f"1+{o.zoom - 1:.3f}*{ramp}"))
            xs.append((cond, f"(iw-iw/zoom)*{o.x:.3f}"))
            ys.append((cond, f"(ih-ih/zoom)*{o.y:.3f}"))
        fc.append(f"[{cur}]zoompan=z='{nest(zs, 1)}':x='{nest(xs, 0)}':y='{nest(ys, 0)}'"
                  f":d=1:s={W}x{H}:fps={FPS},format=yuv420p[vz]")
        cur = "vz"

    # ---- 立ち絵（口パク・表情・目立たせる）：キャストごと ----
    TL = Timeline(proj)
    n_fr = int(total * ENV_RATE) + 1
    for ci, ch in enumerate(proj.casts):
        if not (ch.path and os.path.exists(ch.path)):
            continue
        ch_h = max(2, int(H * ch.size) // 2 * 2)
        mx = int(W * 0.02)
        # 1 コマ（1/30 秒）ごとに「どの絵を・暗くするか・ぴょこぴょこ」を決める
        levels = [0] * n_fr        # 口の開き 0〜2（1 枚の絵から作った口パク用）
        opens = [False] * n_fr     # 口が開いているか（口を開けた絵・ぴょこぴょこ用）
        for v in TL.by_cast.get(ch.uid, []):
            env = envelope_sync(v.path)
            s0 = int(round(v.start * ENV_RATE))
            n = int(v.length * ENV_RATE) + 1
            for i, x in enumerate(mouth_levels(env, ch.sens)[:n]):
                if 0 <= s0 + i < n_fr:
                    levels[s0 + i] = max(levels[s0 + i], x)
            for i, x in enumerate(lip_frames(env, ch.sens)[:n]):
                if x and 0 <= s0 + i < n_fr:
                    opens[s0 + i] = True
        looks = {}
        keys = []
        for f in range(n_fr):
            t = f / ENV_RATE
            lk = TL.look(ch, t)
            looks[lk.key] = lk
            bob = 0
            if rig_ok(lk.rig_dir):
                img = frame_path(lk.rig_dir, levels[f], blink_level(t, lk.blink_every if lk.blink else 0, ch.uid))
            elif lk.path_open and os.path.exists(lk.path_open):
                img = lk.path_open if opens[f] else lk.path
            else:
                img = lk.path
                bob = 1 if opens[f] else 0
            keys.append((img, TL.dim(ch, t), bob))
        spans_by = {}
        f = 0
        while f < n_fr:
            k = keys[f]
            g = f
            while g < n_fr and keys[g] == k:
                g += 1
            spans_by.setdefault(k, []).append((f / ENV_RATE, g / ENV_RATE))
            f = g
        flip = ",hflip" if ch.flip else ""
        hop = TL.hop_expr(ch)
        hop_px = max(2, int(H * HOP_SIZE))
        bob_px = max(2, int(H * 0.015))
        for n_k, ((img, dim, bob), spans) in enumerate(sorted(spans_by.items(), key=lambda kv: -sum(
                b - a for a, b in kv[1]))):
            if not os.path.exists(img):
                continue
            qi = QImage(img)
            if qi.isNull() or qi.height() <= 0:
                continue
            src = img
            if dim:
                src = os.path.join(workdir, f"dim_{ci}_{n_k}.png")
                darken(qi).save(src, "PNG")
            cw = max(2, int(qi.width() * ch_h / qi.height()) // 2 * 2)
            cx = {"left": mx, "center": (W - cw) // 2}.get(ch.position, W - cw - mx) + int(W * ch.dx)
            cy = H - ch_h + int(H * ch.dy)
            covered = sum(b - a for a, b in spans) >= total - 0.05
            # コマの区切りから少し前にずらす（小数の丸めで、どの絵も出ない 1 コマができないように）
            hh = 0.4 / FPS
            expr = "" if covered else "+".join(f"between(t,{a - hh:.4f},{b - hh:.4f})" for a, b in spans)
            lab = f"c{ci}_{n_k}"
            # 最初に出る所から最後に消える所までだけ、絵を流す
            fc.append(still(src, spans[0][0], spans[-1][1], f"scale={cw}:{ch_h}{flip},") + f"[{lab}]")
            ypos = f"{cy}" + (f"-{bob_px}" if bob else "")
            if hop != "0":
                ypos = f"'{ypos}-{hop_px}*({hop})'"
            en = f":enable='{expr}'" if expr else ""
            ev = ":eval=frame" if hop != "0" else ""
            fc.append(f"[{cur}][{lab}]overlay=x={cx}:y={ypos}{ev}{en}:eof_action=pass[v{lab}]")
            cur = f"v{lab}"

    # ---- 重ねる画像 ----
    for k, o in enumerate(proj.overlays):
        if o.kind != "image" or not os.path.exists(o.path) or o.end <= o.start:
            continue
        im = QImage(o.path)
        if im.isNull() or im.width() <= 0:
            continue
        ow = max(2, int(W * o.scale) // 2 * 2)
        oh = max(2, int(im.height() * ow / im.width()) // 2 * 2)
        ox, oy = int(o.x * W - ow / 2), int(o.y * H - oh / 2)
        fc.append(still(o.path, o.start, o.end, f"scale={ow}:{oh},") + f"[ov{k}]")
        fc.append(f"[{cur}][ov{k}]overlay={ox}:{oy}:eof_action=pass[vo{k}]")
        cur = f"vo{k}"

    # ---- テロップ ----
    for k, tp in enumerate(proj.telops):
        if not tp.text.strip() or tp.end <= tp.start:
            continue
        png = os.path.join(workdir, f"telop_{k:03d}.png")
        x, y = render_telop(tp, W, H, png)
        nxt = f"vt{k}"
        fc.append(still(png, tp.start, tp.end) + f"[tl{k}]")
        fc.append(f"[{cur}][tl{k}]overlay={x}:{y}:eof_action=pass[{nxt}]")
        cur = nxt
    if gpu and gpu.get("kind") == "vaapi" and not preview:
        fc.append(f"[{cur}]format=nv12,hwupload[vout]")
    else:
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
    duck = has_voice and bool(bgm_segments(proj, total)) and proj.bgm.duck
    duck_clip = has_voice and getattr(proj, "duck_clips", False) and any(
        c.has_audio and c.volume > 0 for c in proj.clips)
    if has_voice:
        fc.append(f"{''.join(voice_labels)}amix=inputs={len(voice_labels)}:normalize=0:duration=longest[vmix0]")
        outs = ["[vmix]"] + (["[vside]"] if duck else []) + (["[vside2]"] if duck_clip else [])
        if len(outs) > 1:
            fc.append(f"[vmix0]asplit={len(outs)}{''.join(outs)}")
        else:
            fc.append("[vmix0]anull[vmix]")
        mix.append("[vmix]")
        if duck_clip:
            # 声が出ている間は、映像の音（ゲームの音など）を小さくする
            fc.append("[ab][vside2]sidechaincompress=threshold=0.015:ratio=5:attack=40:release=600[abd]")
            mix[0] = "[abd]"

    # ---- 効果音 ----
    for k, o in enumerate(proj.overlays):
        if o.kind != "sound" or not os.path.exists(o.path):
            continue
        args += ["-i", o.path]
        idx = n_in
        n_in += 1
        ms = int(round(o.start * 1000))
        fc.append(f"[{idx}:a]{AFMT},volume={o.volume:.2f},atrim=duration={_f(o.end - o.start)},"
                  f"adelay={ms}:all=1[se{k}]")
        mix.append(f"[se{k}]")

    # ---- BGM（途中で曲を切り替えられる）----
    segs = bgm_segments(proj, total)
    if segs:
        labs = []
        for k, (t0, t1, path, vol) in enumerate(segs):
            L = t1 - t0
            args += ["-stream_loop", "-1", "-i", path]
            idx = n_in
            n_in += 1
            chain = f"[{idx}:a]{AFMT},volume={vol:.3f},atrim=duration={_f(L)}"
            if t0 > 0.01:                       # 切り替わり：ふわっと入る
                chain += f",afade=t=in:st=0:d={_f(min(1.2, L / 3))}"
            fo = min(proj.bgm.fade_out if t1 >= total - 0.01 else 1.2, L / 2)
            if fo > 0:
                chain += f",afade=t=out:st={_f(L - fo)}:d={_f(fo)}"
            if t0 > 0.01:
                ms = int(round(t0 * 1000))
                chain += f",adelay={ms}:all=1"
            fc.append(chain + f"[bg{k}]")
            labs.append(f"[bg{k}]")
        if len(labs) > 1:
            fc.append(f"{''.join(labs)}amix=inputs={len(labs)}:normalize=0:duration=longest[bgm0]")
        else:
            fc.append(f"{labs[0]}anull[bgm0]")
        if duck:
            fc.append("[bgm0][vside]sidechaincompress=threshold=0.015:ratio=6:attack=30:release=500[bgm]")
        else:
            fc.append("[bgm0]anull[bgm]")
        mix.append("[bgm]")

    if len(mix) > 1:
        fc.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,alimiter=limit=0.95[aout]")
    else:
        fc.append("[ab]anull[aout]")

    script = os.path.join(workdir, "filter.txt")
    with open(script, "w", encoding="utf-8") as f:
        f.write(";\n".join(fc))

    args += ["-filter_complex_script", script, "-map", "[vout]", "-map", "[aout]",
             "-t", _f(total), "-r", str(FPS)]
    kind = (gpu or {}).get("kind") if not preview else None
    if kind == "nvenc":
        args += ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23", "-b:v", "0",
                 "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    elif kind == "vaapi":
        args += ["-c:v", "h264_vaapi", "-qp", "22", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    else:
        args += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if kind:
        pass
    elif preview:
        args += ["-preset", "ultrafast", "-crf", "30", "-c:a", "aac", "-b:a", "96k"]
    else:
        args += ["-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "192k",
                 "-movflags", "+faststart"]
    args += ["-progress", "pipe:1", "-nostats", out_path]
    return args, total
