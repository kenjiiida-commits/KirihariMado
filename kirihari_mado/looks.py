"""立ち絵の見た目：セリフごとの表情・話している人を目立たせる

- 表情：台本で「ずんだもん（おどろき）：セリフ」と書くと、そのセリフから
  登録した立ち絵の「おどろき」の絵になる（次にそのキャラが話すまで続く）。
  かっこの中が VOICEVOX の声の種類（ささやき・なみだめ など）なら、声もその種類になる。
- 話している人を目立たせる：話していないキャラを少し暗くし、話し始めにぴょこっと跳ねる。
書き出し（render.py）とプレビュー（preview.py）の両方で使う。
"""
from __future__ import annotations

import bisect
import math
import re

FACE_RE = re.compile(r"^(.+?)\s*[（(]\s*([^（）()]+?)\s*[）)]$")
HOP_LEN = 0.28        # 跳ねる時間（秒）
HOP_SIZE = 0.022      # 跳ねる高さ（画面の高さに対する割合）
DIM = 0.38            # 話していないキャラを暗くする強さ（0〜1）


def split_face(name: str):
    """「ずんだもん（おどろき）」→ ("ずんだもん", "おどろき")。かっこがなければ (name, "")"""
    m = FACE_RE.match((name or "").strip())
    if not m:
        return name, ""
    return m.group(1).strip(), m.group(2).strip()


def face_style(styles, base_sid, face):
    """face が、その声の人の「声の種類」なら、その種類の ID。違えば None
    styles：[(ラベル, ID, 話者名, 種類名)]"""
    if not face or base_sid is None:
        return None
    sp = next((s[2] for s in styles if s[1] == base_sid), None)
    if sp is None:
        return None
    hit = next((s for s in styles if s[2] == sp and s[3] == face), None)
    return hit[1] if hit else None


class Look:
    """立ち絵 1 枚ぶんの見た目"""

    def __init__(self, path="", path_open="", rig_dir="", blink=True, blink_every=4.0, key=""):
        self.path, self.path_open, self.rig_dir = path, path_open, rig_dir
        self.blink, self.blink_every, self.key = blink, blink_every, key


def base_look(cast):
    return Look(cast.path, cast.path_open, cast.rig_dir, cast.blink, cast.blink_every, "")


def look_of(cast, face_id):
    f = (getattr(cast, "faces", None) or {}).get(face_id) if face_id else None
    if not f or not f.get("path"):
        return base_look(cast)
    return Look(f.get("path", ""), f.get("path_open", ""), f.get("rig_dir", ""),
                f.get("blink", cast.blink), f.get("blink_every", cast.blink_every), face_id)


def find_entry(cast, face, items, explicit=None):
    """表情の名前（または番号）から、登録した立ち絵を選ぶ"""
    want = explicit if explicit not in (None, "") else face
    if want in (None, ""):
        return None
    if isinstance(want, int) or (isinstance(want, str) and want.strip().isdigit()):
        k = int(want) - 1
        return items[k] if 0 <= k < len(items) else None
    want = str(want).strip()
    base = None
    if getattr(cast, "lib_id", ""):
        base = next((e for e in items if e.get("id") == cast.lib_id), None)
    charas = {cast.name}
    if base and base.get("chara"):
        charas.add(base["chara"])

    def same_chara(e):
        c = e.get("chara") or ""
        return c in charas or any(c.startswith(x) or x in (e.get("label") or "") for x in charas if x)

    pool = [e for e in items if same_chara(e)] or items
    for cond in (lambda e: e.get("label") == want,
                 lambda e: (e.get("label") or "").endswith(want),
                 lambda e: want in (e.get("label") or ""),
                 lambda e: want in (e.get("chara") or "")):
        hit = next((e for e in pool if cond(e)), None)
        if hit:
            return hit
    return None


def add_face(cast, entry):
    """登録した立ち絵を、そのキャストの表情として覚える → 表情の ID"""
    if entry is None:
        return ""
    if entry.get("id") == getattr(cast, "lib_id", "") and entry.get("path") == cast.path:
        return ""          # ふだんの絵と同じ
    cast.faces = dict(cast.faces or {})
    cast.faces[entry["id"]] = {
        "label": entry.get("label", ""), "path": entry.get("path", ""), "path_open": entry.get("path_open", ""),
        "rig_dir": entry.get("rig_dir", ""), "blink": entry.get("blink", True),
        "blink_every": entry.get("blink_every", 4.0)}
    return entry["id"]


# ---------------------------------------------------------------- 時間ごとの見た目
class Timeline:
    """プロジェクトの声から、「いつ・だれが・どの表情か」をすばやく引く"""

    def __init__(self, proj):
        self.proj = proj
        vs = sorted(proj.voices, key=lambda v: v.start)
        self.order = [(v.start, v.end, proj.cast_of_voice(v), v) for v in vs]
        self.starts = [s for s, *_ in self.order]
        self.by_cast = {}
        for s, e, c, v in self.order:
            if c is not None:
                self.by_cast.setdefault(c.uid, []).append(v)
        self.cast_starts = {k: [v.start for v in vs] for k, vs in self.by_cast.items()}
        n_ch = sum(1 for c in proj.casts if c.path)
        self.focus = bool(getattr(proj, "focus", False)) and n_ch >= 2

    def face_at(self, cast, t):
        """t のときの表情（ID）。そのキャラのいちばん最近のセリフの表情"""
        st = self.cast_starts.get(cast.uid)
        if not st:
            return ""
        i = bisect.bisect_right(st, t + 1e-6) - 1
        return (getattr(self.by_cast[cast.uid][i], "face", "") or "") if i >= 0 else ""

    def look(self, cast, t):
        return look_of(cast, self.face_at(cast, t))

    def speaker(self, t):
        """t のときに話している（最後に話し始めた）キャスト"""
        i = bisect.bisect_right(self.starts, t + 1e-6) - 1
        return self.order[i][2] if i >= 0 else None

    def dim(self, cast, t):
        if not self.focus:
            return False
        sp = self.speaker(t)
        return sp is not None and sp.uid != cast.uid

    def hop(self, cast, t):
        """話し始めにぴょこっと跳ねる量（0〜1）"""
        if not self.focus:
            return 0.0
        st = self.cast_starts.get(cast.uid)
        if not st:
            return 0.0
        i = bisect.bisect_right(st, t) - 1
        if i >= 0 and t < st[i] + HOP_LEN:
            return math.sin(math.pi * (t - st[i]) / HOP_LEN)
        return 0.0

    def hop_expr(self, cast):
        """ffmpeg の式（t の関数で 0〜1）"""
        if not self.focus:
            return "0"
        terms = [f"if(between(t,{v.start:.3f},{v.start + HOP_LEN:.3f}),sin(PI*(t-{v.start:.3f})/{HOP_LEN}),0)"
                 for v in self.by_cast.get(cast.uid, [])]
        return "+".join(terms) or "0"


def darken(img, amount=DIM):
    """QImage を暗くしたもの（透明なところはそのまま）"""
    from PySide6.QtGui import QColor, QImage, QPainter
    out = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(out)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
    p.fillRect(out.rect(), QColor(0, 0, 0, int(255 * amount)))
    p.end()
    return out
