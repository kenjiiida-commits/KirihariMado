"""そらみ窓の台本と録画から、編集指示を自動で作る（AI を使わない）

そらみ窓の台本（.txt）には、セリフ（「話しながら」）と、だれが話すか（「声」）、
場面の区切り（「テロップ」）が書いてある。録画には、そのセリフの声が入っている。
1. 録画の音から「声が出ている所」を見つける（ffmpeg の silencedetect）
2. 台本のセリフと、声の出ている所を順番に対応させる（長さで合わせる）
3. セリフの時刻・場面の区切りがわかるので、そのまま編集指示（plan）にする
   声は VOICEVOX で作り直し、録画の音は消す。キャラの立ち絵・BGM はいつもの設定から。
"""
from __future__ import annotations

import os
import re
import subprocess

SPEAKER_CAST = {"四国めたん": "めたん", "春日部つむぎ": "つむぎ"}
_SUB_RE = re.compile(r"^[^「」\s]{1,12}「.*」$")      # 「ずんだもん「…」」のような字幕（セリフ）


def parse_script(text):
    """→ {"title", "speed", "scenes": [{"title", "captions": [], "lines": [(話者, セリフ)]}]}"""
    scenes = [{"title": "", "captions": [], "lines": []}]
    title = ""
    speed = None
    voice = "ずんだもん"
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cmd, _, arg = line.partition(" ")
        arg = arg.strip()
        if cmd == "声":
            voice = arg or voice
        elif cmd in ("話しながら", "話す"):
            if arg:
                scenes[-1]["lines"].append((voice, arg))
        elif cmd == "テロップ":
            if arg in ("", "なし", "オフ"):
                continue
            a, sep, b = arg.partition("／")
            if not title and sep:
                title = a.strip()
            place = (b if sep else a).strip()
            if scenes[-1]["lines"] or scenes[-1]["title"]:
                scenes.append({"title": place, "captions": [], "lines": []})
            else:
                scenes[-1]["title"] = place
            if not title and len(scenes) == 1:
                title = place
        elif cmd == "字幕":
            if arg and not _SUB_RE.match(arg):
                scenes[-1]["captions"].append(arg)
        elif cmd == "声の速さ":
            try:
                speed = float(arg)
            except ValueError:
                pass
    # セリフのない場面は、次の場面にまとめる（名前は次の場面のもの）
    out = []
    pending_caps = []
    for sc in scenes:
        if not sc["lines"]:
            pending_caps += sc["captions"]
            continue
        sc["captions"] = pending_caps + sc["captions"]
        pending_caps = []
        out.append(sc)
    if out and pending_caps:
        out[-1]["captions"] += pending_caps
    return {"title": title, "speed": speed, "scenes": out}


def speech_segments(video, noise_db=-38, min_gap=0.25):
    """録画の音で、声が出ている所 [(始まり, 終わり)]。音がなければ []"""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-i", video, "-vn", "-af",
                        f"silencedetect=noise={noise_db}dB:d={min_gap}", "-f", "null", "-"],
                       capture_output=True, text=True)
    err = r.stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    segs = []
    t = 0.0
    for i, s in enumerate(starts):
        if s - t > 0.12:
            segs.append((max(0.0, t), s))
        t = ends[i] if i < len(ends) else dur
    if dur - t > 0.12:
        segs.append((t, dur))
    return segs, dur


def align(lines, segs):
    """台本のセリフと声の出ている所を対応させる → セリフごとの (始まり, 終わり)。合わせられなければ None
    セリフ 1 つに、続いた「声の所」をいくつかまとめて割り当てる（文の途中の息つぎで分かれるため）。
    話す長さは文字数にだいたい比例するので、その差がいちばん小さくなる分け方を選ぶ"""
    n, m = len(lines), len(segs)
    if n == 0 or m < n:
        return None
    chars = [max(1, len(re.sub(r"[\s、。！？!?「」…・ー―]", "", t))) for t in lines]
    speech = sum(b - a for a, b in segs)
    rate = speech / sum(chars)
    INF = float("inf")
    # dp[i][j]：はじめの i セリフに、はじめの j 個の「声の所」を割り当てたときの、ずれの合計
    dp = [[INF] * (m + 1) for _ in range(n + 1)]
    back = [[0] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0
    MAXK = 8
    for i in range(1, n + 1):
        exp = chars[i - 1] * rate
        lo = i
        hi = m - (n - i)
        for j in range(lo, hi + 1):
            best, arg = INF, 0
            acc = 0.0
            for k in range(1, min(MAXK, j - (i - 1)) + 1):
                a, b = segs[j - k]
                acc += b - a
                prev = dp[i - 1][j - k]
                if prev == INF:
                    continue
                # 間にはさまる長い無音は、ひとつのセリフの中にはあまりない
                inner_gap = segs[j - 1][1] - segs[j - k][0] - acc
                c = prev + (acc - exp) ** 2 / max(exp, 0.5) + max(0.0, inner_gap - 0.6) * 2.0
                if c < best:
                    best, arg = c, k
            dp[i][j] = best
            back[i][j] = arg
    if dp[n][m] == INF:
        return None
    out = []
    j = m
    for i in range(n, 0, -1):
        k = back[i][j]
        out.append((segs[j - k][0], segs[j - 1][1]))
        j -= k
    out.reverse()
    return out


def _library_image(cast_name):
    """登録した立ち絵から、そのキャラのふだんの絵（番号）"""
    from . import library
    items = library.load()
    same = [(i + 1, e) for i, e in enumerate(items)
            if (e.get("chara") or "").startswith(cast_name) or cast_name in (e.get("label") or "")]
    for word in ("普通", "ふつう", "ノーマル"):
        for n, e in same:
            if word in (e.get("label") or "") or word in (e.get("chara") or ""):
                return n
    return same[0][0] if same else None


def build_plan(script_path, video_path, progress=lambda s: None):
    """台本と録画から、編集指示（dict）を作る。→ (plan, 説明の文)"""
    with open(script_path, encoding="utf-8-sig") as f:
        sc = parse_script(f.read())
    scenes = sc["scenes"]
    lines = [t for s in scenes for _, t in s["lines"]]
    if not lines:
        raise ValueError("台本に「話しながら」のセリフが見つかりませんでした。")
    progress("録画の声を調べています…")
    segs, dur = speech_segments(video_path)
    times = align(lines, segs) if segs else None
    note = ""
    if times is None:
        # 声が見つからない（音なしで録った・BGM が大きい）：時間を均等に配る
        note = "録画の声をうまく見つけられなかったので、セリフの時刻はだいたいで置きました。"
        n = len(lines)
        times = [(dur * (i + 0.2) / n, dur * (i + 0.8) / n) for i in range(n)]
    # 場面の区切り：前の場面の最後のセリフのあと〜この場面の最初のセリフの 1 秒前
    k = 0
    starts = []
    for i, s in enumerate(scenes):
        first = times[k][0]
        if i == 0:
            starts.append(0.0)
        else:
            prev_end = times[k - 1][1]
            starts.append(round(max(prev_end + 0.2, min(first - 1.0, (prev_end + first) / 2 + 0.6)), 2))
        k += len(s["lines"])
    starts.append(round(dur, 2))
    fname = os.path.basename(video_path)
    casts = []
    for s in scenes:
        for sp, _ in s["lines"]:
            name = SPEAKER_CAST.get(sp, sp)
            if all(c["name"] != name for c in casts):
                c = {"name": name, "voice": f"{sp}（ノーマル）"}
                img = _library_image(name)
                if img:
                    c["image"] = img
                casts.append(c)
    for i, c in enumerate(casts[:2]):
        c.setdefault("position", "left" if i == 0 else "right")
    plan_scenes = []
    k = 0
    for i, s in enumerate(scenes):
        a, b = starts[i], starts[i + 1]
        ps = {"title": s["title"] or ("はじめに" if i == 0 else f"場面 {i + 1}"),
              "lines": [], "at": [], "duration": round(b - a, 2),
              "video": [{"file": fname, "from": a, "to": b, "volume": 0.0}]}
        for sp, t in s["lines"]:
            ps["lines"].append(f"{SPEAKER_CAST.get(sp, sp)}：{t}")
            ps["at"].append(round(max(0.0, times[k][0] - a), 2))
            k += 1
        caps = s["captions"]
        if caps:
            L = b - a
            ps["telops"] = [{"text": caps[-1], "from": round(max(0.0, L * 0.4), 1), "to": round(L - 0.3, 1),
                             "position": "top", "size": 52, "box": True}]
        plan_scenes.append(ps)
    if sc["title"]:
        plan_scenes[0]["place"] = False
        plan_scenes[0].setdefault("telops", []).insert(0, {
            "text": sc["title"], "from": 0.5, "to": 6.5, "position": "center", "size": 76,
            "color": "#ffffff", "outline": "#1a3a8a"})
    plan = {"format": "kirihari-plan", "version": 1,
            "title": sc["title"] or os.path.splitext(os.path.basename(script_path))[0],
            "video_size": "横長", "focus": len(casts) >= 2, "scene_titles": True,
            "casts": casts, "line_telop": {"position": "bottom", "box": True},
            "auto": {"from_script": os.path.basename(script_path), "speech_found": len(segs),
                     "lines": len(lines)},
            "scenes": plan_scenes}
    if not note:
        note = f"台本のセリフ {len(lines)} 個を、録画の声の位置に合わせて置きました。"
    return plan, note
