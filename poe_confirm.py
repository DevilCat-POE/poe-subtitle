# -*- coding: utf-8 -*-
"""
逐項確認：把工具沒把握的地方整理成選擇題，選完直接覆蓋 SRT。

給其他工坊的介面呼叫（都用 JSON 溝通，SRT 是「<名稱> 字幕.srt」）：
  python poe_confirm.py list  "<字幕.srt>"            印出 {"items": [...], "notes": [...]}
  python poe_confirm.py apply "<字幕.srt>"            從 stdin 讀 [{"id": 1, "text": "選的或是打的整句", "all": false}, ...]
                                                      text 是空字串＝刪掉這句；all＝其他句的同一個錯字也一起改
                                                      加上 "prev": true 接回上一句、"next": true 接到下一句，false 拆開
                                                      不是題目的句子用 {"at": 開始秒數, "text": "整句"} 改

每一項：id、start／end（秒）、text（產生時的句子）、now（SRT 裡現在的句子，null＝已刪掉）、why（為什麼要確認）、
        options（2～3 個：text 整句、note 說明、word 換了什麼、others 其他還有幾句有同一個錯字）、done（選過了沒）、
        prev／next（有沒有跟上一句、下一句接在一起；now 仍然只是自己那一段）
notes 是沒有字可以選的提醒（某一段沒有字幕、句子過長），只能去聽。
第一次覆蓋前會把原檔另存成「<名稱> 字幕.備份.srt」，之後不再動它。
"""
import json
import os
import re
import shutil
import sys
from pathlib import Path

import poe_subtitle as ps

SUFFIX = ".確認.json"
MAX_OPTIONS = 3                                             # 含「維持原樣」
# 跟 poe_subtitle 的 _HINT_KINDS、_HINT_RE 相同；自己留一份，舊版字幕工坊（v0.1.72 以前沒有這兩個）也能用
_HINT_KINDS = ("待確認詞", "疑似遊戲名詞", "疑似詞條(差一字)", "疑似詞條(同音)")
_HINT_RE = re.compile(r"^「(.+?)」(?:可能是|→)「(.+?)」|^(.+?) → (.+?)？$")
_LINE_RE = re.compile(r"^\[([\d:]+)\] (.+)$")


def side_path(srt):
    return Path(srt).with_suffix(SUFFIX)


def backup_path(srt):
    return Path(srt).with_suffix(".備份.srt")


def _swap(text, a, b):
    """把句子裡的 a 換成 b（不分大小寫，字中間有空格也算）。"""
    return re.sub(r"\s*".join(map(re.escape, re.sub(r"\s", "", a))), lambda _: b, text, flags=re.I)


def _find(cues, t, want=None, slack=1.5, skip=()):
    """時間 t 附近、而且符合條件的那一句；報告只寫到秒，所以留一點誤差。"""
    near = [(max(c["start"] - t, t - c["end"], 0), abs(c["start"] - t), i) for i, c in enumerate(cues)
            if c["start"] - slack <= t <= c["end"] + slack and (want is None or want(c["text"])) and i not in skip]
    return min(near)[2] if near else None


_TEN_RE = re.compile(r"(?<![\d.])([2-9])8(?![\d.%萬千百級件DdCc])")    # 28 可能是 20%


def _letters(s):
    """只差標點、空格的寫法不算另一個選項。"""
    return re.sub(r"[\W_]+", "", s).lower() + "".join(re.findall(r"[%+]", s))


def has_other(text, options):
    """AI 猜的寫法裡有沒有和原句不一樣的（28 自己會補上 20%，也算有）。"""
    return bool(_TEN_RE.search(text)) or any(_letters(x) != _letters(text) for x in options)


def same_word(cues, it, done):
    """這題改掉的字，其他還沒確認的句子也有，就回傳 (聽錯的, 改成, 幾句)，讓使用者一次改完；沒有就回傳 None。
    只找不成詞的寫法：「之前→今天」這種每句都不一樣，不可以一起改。"""
    import poe_learn as L
    old, new = ("".join(x.split()) for x in (it["text"], it["now"] or ""))
    if not new or _letters(old) == _letters(new):
        return None
    ends, k = [0], 0
    for w in L.Q.jieba.lcut(L.Q._t2s(old), HMM=False):
        k += len(w)
        ends.append(k)
    for i1, i2, j1, j2 in L._changes(old, new):
        if i1 == i2 or j1 == j2:
            continue
        x, y = max(e for e in ends if e <= i1), min(e for e in ends if e >= i2)
        if y - x < 2:                                       # 一個字太容易換錯，連旁邊的詞一起看
            y, x = (min(e for e in ends if e > y), x) if y < len(old) else (y, max([e for e in ends if e < x] or [0]))
        a, b = old[x:y], new[j1 - (i1 - x):j2 + y - i2]
        if j1 < i1 - x or new[j1 - (i1 - x):j1] != old[x:i1] or new[j2:j2 + y - i2] != old[i2:y] \
                or not 2 <= len(a) <= 8 or a.lower() in b.lower() or re.fullmatch(r"[\W\d_]+", a) \
                or L.Q.jieba.dt.FREQ.get(L.Q._t2s(a)) or L._alike(a, b) < .6:
            continue
        n = sum(_swap(c["text"], a, b) != c["text"] and not any(abs(c["start"] - s) < .002 for s in done) for c in cues)
        if n:
            return a, b, n
    return None


def build(cues, flags, issues, suggested=(), sounds=None, doubts=(), past=(), low=True):
    """整理成選擇題，同一句的好幾個疑點合成一題。doubts：AI 覺得怪的 [(第幾句, 可能的整句, 哪裡怪)]；
    past：使用者以前改過的 [(聽錯的, 正確的)]；low=False：只是辨識沒把握、沒有其他疑點的句子不問
    （AI 整份看過時用：實測這種題目 340 題只有 47 題真的有錯，佔掉太多按的次數）。sounds(句子) → [(聽到的, 可能是)]，用來替低信心的句子找候選。"""
    found, notes = {}, []

    def item(i):
        return found.setdefault(i, {"why": [], "opts": [], "drop": False})

    def swap(i, a, b, note):
        new = _swap(cues[i]["text"], a, b)
        if new != cues[i]["text"]:
            item(i)["opts"].append({"text": new, "note": note, "word": [a, b]})

    for t, old, new, why in sorted(suggested):              # AI 看過前後文，排在最前面
        i = _find(cues, t, lambda x: x == old)
        if i is not None and new != old:
            it = item(i)
            it["why"].append("AI 建議修改，但沒有把握")
            it["opts"].append({"text": new, "note": "AI 建議" + (f"：{why}" if why else "")})
    for i, c in enumerate(cues):                            # 你以前改過的字又出現了
        flat = re.sub(r"\s", "", c["text"]).lower()
        for a, b in past:
            if a.lower() in flat:
                item(i)["why"].append(f"你以前把「{a}」改成「{b}」")
                swap(i, a, b, "你以前改過")
    for i, texts, why in doubts:
        it = item(i)
        it["why"].append("AI 覺得怪怪的" + (f"：{why}" if why else ""))
        it["ask"] = True
        text = cues[i]["text"]
        ten = _TEN_RE.sub(r"\g<1>0%", text)
        if ten != text:
            it["opts"].append({"text": ten, "note": "「二十趴」常聽成 28"})
        it["opts"] += [{"text": x, "note": "AI 猜的"} for x in texts if _letters(x) != _letters(text)]
    left = {}                                               # 每個疑點在每一句還剩幾個沒對到，附近有好幾句同樣的字才不會都算到同一句
    for t, kind, msg in sorted(flags):
        m = _HINT_RE.match(msg)
        a, b = (m[1] or m[3], m[2] or m[4]) if m else ("", "")
        used = {i for (i, *pair), n in left.items() if pair == [a, b] and n < 1}
        i = _find(cues, t, lambda x: a and _swap(x, a, b) != x, skip=used)
        if i is None:
            if not m:
                notes.append({"start": t, "text": f"{kind}：{msg}"})
            continue                                        # 有配對卻找不到＝AI 已經改掉了
        flat = [re.sub(r"\s", "", x).lower() for x in (cues[i]["text"], a)]
        left[i, a, b] = left.get((i, a, b), flat[0].count(flat[1])) - 1
        item(i)["why"].append(f"「{a}」可能是「{b}」")
        swap(i, a, b, kind)
    for t, kind, msg in sorted(issues):
        i = _find(cues, t) if kind in ("低信心", "疑似幻聽") else None
        if i is None:
            notes.append({"start": t, "text": f"{kind}：{msg}"})
            continue
        if kind == "低信心" and not low and i not in found:
            continue
        it = item(i)
        it["why"].append("辨識沒把握，請聽原音" if kind == "低信心" else "連續重複，可能是幻聽")
        it["drop"] = True
        for a, b in (sounds(cues[i]["text"]) if sounds else []):
            swap(i, a, b, "讀音相近")

    items = []
    for i in sorted(found):
        text, it = cues[i]["text"], found[i]
        opts = [{"text": text, "note": "維持原樣"}]
        for o in it["opts"]:
            if len(opts) < MAX_OPTIONS and o["text"] not in [x["text"] for x in opts]:
                if "word" in o:
                    o["others"] = sum(_swap(c["text"], *o["word"]) != c["text"] for k, c in enumerate(cues) if k != i)
                opts.append(o)
        if it["drop"] and len(opts) < MAX_OPTIONS:
            opts.append({"text": "", "note": "刪掉這句"})
        if len(opts) < 2 and not it.get("ask"):             # AI 猜不出來的也要問，讓你自己打
            continue
        items.append({"id": len(items) + 1, "start": cues[i]["start"], "end": cues[i]["end"], "text": text, "now": text,
                      "why": list(dict.fromkeys(it["why"])), "options": opts, "done": False})
    return {"items": items, "notes": sorted(notes, key=lambda n: n["start"])}


def _write(path, text):
    """先寫暫存檔再換過去，中途斷掉不會留下寫一半的檔案。"""
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    os.replace(tmp, path)


def save(srt, data):
    _write(side_path(srt), json.dumps(data, ensure_ascii=False, indent=1))


def _sec(s):
    t = 0
    for p in s.split(":"):
        t = t * 60 + int(p)
    return t


def from_review(srt):
    """v0.1.74 以前產生的字幕沒有確認檔，就從 字幕.review.txt 讀回來。"""
    review = Path(srt).with_suffix(".review.txt")
    if not review.exists():
        return {"items": [], "notes": []}
    cues, part = ps.parse_srt(srt), ""
    flags, issues, suggested = [], [], []
    for ln in review.read_text(encoding="utf-8-sig").splitlines():
        if ln.startswith("## "):
            part = ln[3:4]
            continue
        m = _LINE_RE.match(ln)
        if not m:
            continue
        t, body = _sec(m[1]), m[2]
        if part == "二" and "：" in body:
            kind, msg = body.split("：", 1)
            said = re.search(r"「(.+)」", msg) if kind in ("低信心", "疑似幻聽", "過寬") else None
            if said and _find(cues, t, lambda x: said[1] in x.replace("\n", " ")) is None:
                continue                                    # 產生之後已經改過這一句
            if kind in _HINT_KINDS:
                flags.append((t + .7, kind, msg))           # 只寫到秒（平均差半秒），而且還沒加上字幕延後的 0.2 秒
            else:
                issues.append((t, kind, msg))
        elif part == "四" and " → " in body:
            i = _find(cues, t, lambda x: body.startswith(x + " → "))
            if i is not None:
                old = cues[i]["text"]
                w = re.match(r"(.+?)(?:（(.*)）)?$", body[len(old) + 3:])
                suggested.append((t, old, w[1], w[2] or ""))
    return build(cues, flags, issues, suggested)


def _locate(cues, it):
    """這一項現在是第幾段：時間要對得上。找不到就是使用者在別的軟體刪掉或是改了時間。"""
    if it["now"] is None:
        return None
    return next((i for i, c in enumerate(cues) if abs(c["start"] - it["start"]) < 0.002), None)


def _glue(a, b):
    """兩句接起來：中文直接接，英文字或數字相連才補空格。"""
    return a + (" " if re.search(r"[A-Za-z0-9]$", a) and re.match(r"[A-Za-z0-9]", b) else "") + b


def _merge(parts):
    """把接在一起的段落合成 SRT 的一句。回傳 (句子, 哪幾段是接起來的)；後者要存起來，之後才拆得開。"""
    cues, groups = [], []
    for c in parts:
        if c.get("join") and cues:
            cues[-1].update(end=c["end"], text=_glue(cues[-1]["text"], c["text"]))
            groups[-1].append(c)
        else:
            cues.append({k: c[k] for k in ("start", "end", "text")})
            groups.append([c])
    return cues, [[{k: c[k] for k in ("start", "end", "text")} for c in g] for g in groups if len(g) > 1]


def parts(srt, data):
    """SRT 的每一句，接起來的拆回原本的段落（join＝接在前一段後面）。在別的軟體改過的就當成一般的一句。"""
    out = []
    for c in ps.parse_srt(srt):
        g = next((g for g in data.get("groups", []) if abs(g[0]["start"] - c["start"]) < 0.002
                  and _merge([dict(x, join=True) for x in g])[0][0]["text"] == c["text"]), None)
        out += [dict(x, join=k > 0) for k, x in enumerate(g)] if g else [c]
    return out


def load(srt):
    """讀確認清單，並換成 SRT 裡現在的句子（使用者可能在別的軟體改過）。"""
    p = side_path(srt)
    data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else from_review(srt)
    cues = parts(srt, data)
    for it in data["items"]:
        i = _locate(cues, it)
        it["prev"] = i is not None and bool(cues[i].get("join"))
        it["next"] = i is not None and i + 1 < len(cues) and bool(cues[i + 1].get("join"))
        now = cues[i]["text"] if i is not None else None
        if now != it["now"]:
            it["now"], it["done"] = now, True
    return data


def apply(srt, picks):
    """套用選擇並覆蓋 SRT，只動選到的句子；除了接起來的句子，時間軸不變。回傳更新後的清單，加上 changed（改了幾句）。"""
    srt = Path(srt)
    data = load(srt)
    cues = parts(srt, data)
    before = [(c["start"], c["text"]) for c in _merge(cues)[0]]
    by_id = {it["id"]: it for it in data["items"]}
    everywhere = []
    for p in picks:
        if "at" in p:                                       # 上一句、下一句：只改字
            c = next((c for c in cues if abs(c["start"] - p["at"]) < 0.002), None)
            if c is None:
                raise ValueError("找不到這一句，字幕可能在別的軟體改過，請重新打開這個視窗")
            c["text"] = " ".join(str(p["text"]).split()) or c["text"]
            for it in data["items"]:
                if abs(it["start"] - p["at"]) < 0.002:
                    it["now"], it["done"] = c["text"], True
            continue
        it = by_id[p["id"]]
        new = " ".join(str(p["text"]).split())
        i = _locate(cues, it)
        if i is None and new:                               # 之前刪掉的又選回來
            i = sum(c["start"] < it["start"] for c in cues)
            inside = i < len(cues) and bool(cues[i].get("join"))
            cues.insert(i, {"start": it["start"], "end": it["end"], "text": new, "join": inside})
        elif i is not None and new:
            cues[i]["text"] = new
        elif i is not None:
            if i + 1 < len(cues) and not cues[i].get("join"):
                cues[i + 1]["join"] = False                 # 後面那段原本接在這句，不可以變成接到更前面
            del cues[i]
        if new and "prev" in p and i > 0:
            cues[i]["join"] = bool(p["prev"])
        if new and "next" in p and i + 1 < len(cues):
            cues[i + 1]["join"] = bool(p["next"])
        it["now"], it["done"] = new or None, True
        if p.get("same"):
            got = same_word(cues, it, {x["start"] for x in data["items"] if x["done"]})
            everywhere += [got[:2]] if got else []
        if p.get("all"):
            everywhere += [o["word"] for o in it["options"] if o["text"] == new and "word" in o]
    kept = {it["start"] for it in data["items"] if it["done"]}  # 選過的句子不會被「一起改」蓋掉
    for a, b in everywhere:
        for c in cues:
            if not any(abs(c["start"] - s) < 0.002 for s in kept):
                c["text"] = _swap(c["text"], a, b)
    lines, data["groups"] = _merge(cues)
    after = [(c["start"], c["text"]) for c in lines]
    if after != before:
        if not data.get("backup"):                          # 重新產生字幕後清單是新的，備份也跟著換成新的原檔
            shutil.copy2(srt, backup_path(srt))
            data["backup"] = True
        _write(srt, "".join(f"{n}\r\n{ps.fmt_srt(c['start'])} --> {ps.fmt_srt(c['end'])}\r\n"
                            + c["text"].replace("\n", "\r\n") + "\r\n\r\n" for n, c in enumerate(lines, 1)))
    for it in data["items"]:                                # 被「一起改」改到的項目也要更新
        i = _locate(cues, it)
        if i is not None and cues[i]["text"] != it["now"]:
            it["now"], it["done"] = cues[i]["text"], True
        it["prev"] = i is not None and bool(cues[i].get("join"))
        it["next"] = i is not None and i + 1 < len(cues) and bool(cues[i + 1].get("join"))
    save(srt, data)
    data["changed"] = len({t for t, _ in set(before) ^ set(after)})
    return data


def main(argv=None):
    a = sys.argv[1:] if argv is None else argv
    if len(a) != 2 or a[0] not in ("list", "apply"):
        sys.exit(__doc__)
    data = load(a[1]) if a[0] == "list" else apply(a[1], json.loads(sys.stdin.buffer.read().decode("utf-8")))
    sys.stdout.buffer.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
