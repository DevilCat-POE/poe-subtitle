"""講稿對齊：有講稿時，字幕照講稿的每一行斷句，錯字也換成講稿的寫法，時間軸依語音辨識重算。

用法（poe_subtitle.py 會自動呼叫）：
  影片旁邊放同名的「<影片檔名>.txt」或「<影片檔名> 講稿.txt」，工具就會照講稿斷句。
  也可以用 --script 指定講稿檔。
"""
import difflib
import re
from pathlib import Path

SEP = set(" ?")
SKIP_INSERT = 8          # 講稿有、但語音對不上的連續字數超過這個，視為沒唸，不放進字幕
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
    """既有字幕（沒有逐字時間）→ 每個字平均分配該句的時間。"""
    out = []
    for c in cues:
        t = [ch for ch in c["text"].replace("\n", " ") if ch not in SEP]
        n = max(len(t), 1)
        for i, ch in enumerate(t):
            out.append((ch, c["start"] + (c["end"] - c["start"]) * i / n,
                        c["start"] + (c["end"] - c["start"]) * (i + 1) / n))
    return out


def align(chars, lines, log=None):
    """chars: [(字, 開始, 結束)]（不含空白）；lines: 講稿各行。
    回傳 (cues, extra)：cues 是照講稿斷好的字幕；extra 是講稿外的語音片段 [(起, 迄)] 字元索引，交給原本的斷句處理。"""
    log = log if log is not None else []
    S, line_of, after = [], [], []
    for li, ln in enumerate(lines):
        for ch in ln:
            if ch in SEP:
                if S and line_of[-1] == li:
                    if ch == "?":
                        after[-1]["q"] = True
                    else:
                        after[-1]["sp"] = True
                continue
            S.append(ch)
            line_of.append(li)
            after.append({"q": False, "sp": False})
    sp = [c[0] for c in chars]
    sm = difflib.SequenceMatcher(None, [c.lower() for c in sp], [c.lower() for c in S], autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size]
    if not blocks or sum(b.size for b in blocks) < len(S) * 0.3:
        log.append((0.0, "講稿", "講稿和語音對不太起來（相符不到三成），沒有套用講稿"))
        return None, None
    # 只在講稿涵蓋的語音範圍內對齊：去掉頭尾零星的巧合配對
    big = [b for b in blocks if b.size >= 4] or blocks
    i_lo = big[0].a - big[0].b if big[0].b < 6 else big[0].a
    i_lo = max(0, i_lo)
    i_hi = min(len(sp), big[-1].a + big[-1].size + (len(S) - big[-1].b - big[-1].size))
    sm = difflib.SequenceMatcher(None, [c.lower() for c in sp[i_lo:i_hi]], [c.lower() for c in S], autojunk=False)

    tim = [None] * len(S)            # 每個講稿字的 (開始, 結束)
    extra = []
    if i_lo > 0:
        extra.append((0, i_lo))
    for tag, a1, a2, j1, j2 in sm.get_opcodes():
        a1 += i_lo
        a2 += i_lo
        if tag == "equal":
            for d in range(a2 - a1):
                tim[j1 + d] = chars[a1 + d][1:]
        elif tag == "replace":
            n, L = a2 - a1, j2 - j1
            s0, e0 = chars[a1][1], chars[a2 - 1][2]
            for d in range(L):
                tim[j1 + d] = (s0 + (e0 - s0) * d / L, s0 + (e0 - s0) * (d + 1) / L)
        elif tag == "delete":
            if a2 - a1 > EXTRA_SPEECH:
                extra.append((a1, a2))
        else:  # insert：講稿有、語音沒有
            seg = "".join(S[j1:j2])
            if j2 - j1 > SKIP_INSERT:
                for d in range(j1, j2):
                    tim[d] = "skip"
                t0 = chars[a1 - 1][2] if a1 > 0 else chars[0][1]
                log.append((t0, "講稿沒唸到", f"「{seg}」沒放進字幕，有唸的話請手動補上"))
    if i_hi < len(sp):
        extra.append((i_hi, len(sp)))
    # 短的漏字：用前一個字的時間
    last = None
    for j in range(len(S)):
        if tim[j] is None:
            tim[j] = (last[1], last[1]) if last else None
        elif tim[j] != "skip":
            last = tim[j]

    cues = []
    for li, ln in enumerate(lines):
        idx = [j for j in range(len(S)) if line_of[j] == li and tim[j] not in (None, "skip")]
        if not idx:
            continue
        txt = ""
        for j in idx:
            txt += S[j] + ("?" if after[j]["q"] else "") + (" " if after[j]["sp"] else "")
            if j + 1 < len(S) and tim[j + 1] == "skip" and line_of[j + 1] == li and not txt.endswith(" "):
                txt += " "
        cues.append({"start": min(tim[j][0] for j in idx), "end": max(tim[j][1] for j in idx),
                     "text": " ".join(txt.split())})
    return cues, extra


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
