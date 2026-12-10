"""講稿校字：有講稿時，斷句和時間軸維持工具原本的（實測和人工斷句 94～100% 吻合），
只把聽錯的字換成講稿的寫法；口說多出來的字保留，講稿沒唸到的段落列進報告。

用法（poe_subtitle.py 會自動呼叫）：
  影片旁邊放同名的「<影片檔名>.txt」或「<影片檔名> 講稿.txt」，工具就會照講稿校字。
  也可以用 --script 指定講稿檔。
"""
import difflib
import re
from pathlib import Path

SEP = set(" ?")
SKIP_INSERT = 4          # 講稿有、但語音對不上的連續字數超過這個，視為沒唸，不放進字幕
EXTRA_SPEECH = 8         # 語音有、講稿沒有的連續字數超過這個，視為即興口說，另外成句


def find_script(src, stem):
    """在影片（或字幕、原文.json）旁邊找講稿。"""
    d = Path(src).parent
    base = stem.replace(" 字幕", "").replace("_字幕", "")
    for name in (f"{base} 講稿.txt", f"{base}_講稿.txt", f"{base}.txt"):
        p = d / name
        if p.exists() and p.resolve() != Path(src).resolve():
            return p
    return None


def read_text(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp950", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace")


def clean_line(ln):
    ln = ln.strip()
    ln = re.sub(r"^[:：]", "", ln)
    ln = ln.replace("= =", "").replace("==", "").replace("*", "")
    ln = re.sub(r"\.{3,}|…+", " ", ln)
    ln = re.sub(r"[”“\"「」『』]", "", ln)
    ln = ln.replace("？", "?").replace("：", " ").replace("、", " ").replace("，", " ").replace("。", " ")
    if not re.search(r"\)\s*/", ln):              # 算式 (10+3)/2 保留括號，其餘括號拿掉
        ln = re.sub(r"[(（]", " ", ln)
        ln = re.sub(r"[)）]", "", ln)
    ln = re.sub(r"(?<![0-9A-Za-z])88$", "掰掰", ln.strip())
    return " ".join(ln.split())


def script_lines(text):
    return [c for c in (clean_line(x) for x in text.splitlines()) if c]


def chars_from_cues(cues):
    """字幕 → 逐字 (字, 開始, 結束, 句號)：每個字平均分配該句的時間。"""
    out = []
    for ci, c in enumerate(cues):
        t = [ch for ch in c["text"].replace("\n", " ") if ch not in SEP]
        n = max(len(t), 1)
        for i, ch in enumerate(t):
            out.append((ch, c["start"] + (c["end"] - c["start"]) * i / n,
                        c["start"] + (c["end"] - c["start"]) * (i + 1) / n, ci))
    return out


def _script_stream(lines):
    S, line_of, after = [], [], []
    for li, ln in enumerate(lines):
        for ch in ln:
            if ch in SEP:
                if S and line_of[-1] == li:
                    after[-1]["q"] = after[-1]["q"] or ch == "?"
                    after[-1]["sp"] = after[-1]["sp"] or ch == " "
                continue
            S.append(ch)
            line_of.append(li)
            after.append({"q": False, "sp": False})
    return S, line_of, after


SNAP_LINE = 0     # 實測（1210 人工版）：吸附到講稿換行反而改壞較多，預設關閉
SNAP_SPACE = 0


def apply_script(cues, lines, log=None):
    """保留原本的斷句（切點），只做兩件事：
    1. 文字換成講稿的寫法（聽錯的字），口說多出來的字保留，講稿沒唸的長段落拿掉；
    2. 切點離講稿換行／空格只差幾個字時，挪到換行／空格處（避免「點傷來源點傷｜通常」這種切法）。
    講稿以外的句子（開場、即興）原樣保留。"""
    log = log if log is not None else []
    if not cues:
        return cues
    chars = chars_from_cues(cues)
    S, line_of, after = _script_stream(lines)
    sp = [c[0].lower() for c in chars]
    sm = difflib.SequenceMatcher(None, sp, [c.lower() for c in S], autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size >= 4]
    if not blocks or sum(b.size for b in blocks) < len(S) * 0.3:
        log.append((0.0, "講稿", "講稿和語音對不太起來（相符不到三成），沒有套用講稿"))
        return cues
    i_lo = max(0, blocks[0].a - blocks[0].b)
    i_hi = min(len(sp), blocks[-1].a + blocks[-1].size + (len(S) - blocks[-1].b - blocks[-1].size))
    ci_lo, ci_hi = chars[i_lo][3], chars[i_hi - 1][3]          # 講稿涵蓋的句子範圍
    a0 = next(k for k, c in enumerate(chars) if c[3] == ci_lo)
    a1 = max(k for k, c in enumerate(chars) if c[3] == ci_hi) + 1
    sm = difflib.SequenceMatcher(None, sp[a0:a1], [c.lower() for c in S], autojunk=False)

    # 依對齊順序排出字流：tok = [文字, 開始, 結束, 講稿索引或 None, 對應語音字索引]
    toks = []
    for tag, i1, i2, j1, j2 in _merge_ops(sm.get_opcodes(), sp[a0:a1]):
        i1 += a0
        i2 += a0
        if tag == "equal":
            for d in range(i2 - i1):
                c = chars[i1 + d]
                toks.append([S[j1 + d], c[1], c[2], j1 + d, i1 + d])
        elif tag == "replace":
            n, L = i2 - i1, j2 - j1
            s0, e0 = chars[i1][1], chars[i2 - 1][2]
            for d in range(L):
                toks.append([S[j1 + d], s0 + (e0 - s0) * d / L, s0 + (e0 - s0) * (d + 1) / L,
                             j1 + d, i1 + min(n - 1, d * n // L)])
        elif tag == "delete":                                   # 口說有、講稿沒有：保留口說
            if all(chars[k][0].isascii() and chars[k][0].isalpha() for k in range(i1, i2)) and i1 > 0 \
                    and i2 < len(chars) and chars[i1 - 1][0].isalpha() and chars[i2][0].isascii() and chars[i2][0].isalpha():
                continue                                        # 英文字中間多出的字母（SOR ↔ SR）
            for k in range(i1, i2):
                c = chars[k]
                toks.append([c[0], c[1], c[2], None, k])
        else:                                                   # 講稿有、口說沒有
            seg = "".join(S[j1:j2])
            if j2 - j1 > SKIP_INSERT or i1 == a0:
                t0 = chars[i1 - 1][2] if i1 > 0 else chars[0][1]
                if i1 > a0 or j1 > 0:
                    log.append((t0, "講稿沒唸到", f"「{seg}」沒放進字幕，有唸的話請手動補上"))
                continue
            t0 = chars[i1 - 1][2]
            for d in range(j1, j2):
                toks.append([S[d], t0, t0, d, i1 - 1])
    if not toks:
        return cues
    # 原本的切點：語音字所屬的句子換了，就是切點
    cuts = [0]
    for t in range(1, len(toks)):
        if chars[toks[t][4]][3] != chars[toks[t - 1][4]][3]:
            cuts.append(t)
    # 講稿的換行／空格位置（在字流裡）
    def brk(t):
        j, jp = toks[t][3], None
        for u in range(t - 1, -1, -1):
            if toks[u][3] is not None:
                jp = toks[u][3]
                break
        if j is None or jp is None or j != jp + 1:
            return 0
        if line_of[j] != line_of[jp]:
            return 2
        return 1 if after[jp]["sp"] else 0
    snapped = [0]
    for c in cuts[1:]:
        best = c
        if SNAP_LINE and brk(c) != 2:
            for d in range(1, SNAP_LINE + 1):
                hit = [t for t in (c - d, c + d) if 0 < t < len(toks) and brk(t) == 2]
                if hit:
                    best = hit[0]
                    break
            else:
                if brk(c) == 0:
                    for d in range(1, SNAP_SPACE + 1):
                        hit = [t for t in (c - d, c + d) if 0 < t < len(toks) and brk(t) == 1]
                        if hit:
                            best = hit[0]
                            break
        if best > snapped[-1]:
            snapped.append(best)
    snapped.append(len(toks))
    out = []
    for a, b in zip(snapped, snapped[1:]):
        seg = toks[a:b]
        txt = ""
        for k, tk in enumerate(seg):
            txt += tk[0]
            j = tk[3]
            if j is not None and k + 1 < len(seg):
                if after[j]["q"]:
                    txt += "?"
                nj = seg[k + 1][3]
                if after[j]["sp"] or (nj is not None and line_of[nj] != line_of[j]):
                    txt += " "
            elif j is not None and after[j]["q"]:
                txt += "?"
        txt = " ".join(txt.split())
        if txt:
            out.append({"start": seg[0][1], "end": seg[-1][2], "text": txt})
    return [dict(c) for c in cues[:ci_lo]] + finalize(out) + [dict(c) for c in cues[ci_hi + 1:]]


def _merge_ops(ops, sp):
    """把夾在兩個差異中間、只有 1～2 字相同的片段併成一個替換，避免「營運制／運營制」對成「運營運制」；
    英文單字只對到一部分（Pay to Win ↔ PTW）也整個換成講稿寫法。"""
    ops = [list(o) for o in ops]
    out = []
    for o in ops:
        out.append(o)
        while len(out) >= 3 and out[-1][0] != "equal" and out[-2][0] == "equal" and out[-3][0] != "equal" \
                and (all(c.isascii() for c in sp[out[-3][1]:out[-1][2]]) and out[-3][2] > out[-3][1]
                     or out[-2][2] - out[-2][1] <= 2 and {out[-3][0], out[-1][0]} not in ({"delete"}, {"insert"})):
            c, b, a = out.pop(), out.pop(), out.pop()
            out.append(["replace", a[1], c[2], a[3], c[4]])
    return [tuple(o) for o in out]


def finalize(cues, min_dur=0.4):
    cues.sort(key=lambda c: c["start"])
    for a, b in zip(cues, cues[1:]):
        if a["end"] > b["start"]:
            a["end"] = max(a["start"] + 0.05, b["start"])
    for i, c in enumerate(cues):
        if c["end"] - c["start"] < min_dur:
            nxt = cues[i + 1]["start"] if i + 1 < len(cues) else c["start"] + min_dur
            c["end"] = min(c["start"] + min_dur, nxt) if nxt > c["start"] else c["start"] + min_dur
    return cues
