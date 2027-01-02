# -*- coding: utf-8 -*-
"""
自動學習：你改好的字幕不用匯出、不用通知，下次產生字幕時會自己拿來學。

每次辨識完，原文庫會留一份「工具原始字幕.srt」，並記下字幕輸出到哪裡。下一支影片開始時，
把原文庫每支影片和你改好的那份字幕比一次（輸出資料夾、下載、圖片、桌面、影片裡檔名有片名的 .srt，看 final_srt），
改過的地方分成兩種：
  1. 很有把握的（改成遊戲名詞、字數一樣、4 個字以上、讀音像、不是日常用語、你別的影片也沒有這樣寫）
     → 個人自動學習術語補充.csv，下一支直接替換
  2. 其他的 → 只當線索：給 AI 校對參考，句子裡又出現同樣的字就列進逐項確認
這兩個檔每次都從頭重算，你把字改回來，學錯的那條就會自己消失。檔名是「個人」開頭，不會上傳，更新也不會蓋掉。
不想要某一條：寫進 個人不要學.txt，一行一個聽錯的寫法。

單獨執行：python poe_learn.py [字幕輸出資料夾]     重新學一次，並列出學到什麼
"""
import csv
import difflib
import json
import os
import re
import sys
from pathlib import Path

import poe_archive
import poe_phonetic as Q

BASE = Path(__file__).resolve().parent
RULES, MEMORY, SKIP = "個人自動學習術語補充.csv", "個人自動學習紀錄.json", "個人不要學.txt"
PLACES = [Path.home() / x for x in ("Downloads", "Pictures", "Desktop", "Videos")]      # 改好的字幕另存時常放的地方（只看最外層）
NOT_FINAL = (".備份", ".修正前")
MAX_LEN = 8                                                 # 改一大段的是重寫句子，不是聽錯
MIN_CHANGED = 10                                            # 沒有用逐項確認時，至少改這麼多處才算整支改完
_CJK = re.compile(r"[一-鿿]")
_WORDISH = re.compile(r"[一-鿿A-Za-z0-9%+]+")
_NUMBER = re.compile(r"\d|^[零一二兩三四五六七八九十百千萬]+$")      # 數字每次都不一樣，學了只會亂提示
_SAME = str.maketrans("它她妳", "他他你")


def _changes(a, b):
    """兩份字幕不同的地方 [起, 迄, 新起, 新迄]；中間只隔一個字的算同一處。"""
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if out and i1 - out[-1][1] <= 1:
            out[-1][1], out[-1][3] = i2, j2
        else:
            out.append([i1, i2, j1, j2])
    return out


def extract(a, b, common, known):
    """工具字幕 a、改好的字幕 b（都沒有空格）→ {聽錯的寫法: (改成, 次數)}。聽錯的寫法補到詞的邊界，至少 3 個字。"""
    cut, k = {0}, 0
    for w in Q.jieba.lcut(Q._t2s(a), HMM=False):
        k += len(w)
        cut.add(k)
    found, seen = {}, {}
    for i1, i2, j1, j2 in _changes(a, b):
        if i1 == i2 or j1 == j2 or i2 - i1 > MAX_LEN or j2 - j1 > MAX_LEN:
            continue                                        # 純補字、純刪字學不到「錯字→正字」
        left = max(c for c in range(i1, -1, -1) if c in cut)
        right = next((c for c in range(i2, len(a) + 1) if c in cut), len(a))
        spans = sorted((r - x, x, r) for x in range(left, max(left - 4, -1), -1) for r in range(right, min(right + 4, len(a)) + 1)
                       if x in cut and r in cut)
        for size, x, r in spans:
            dx, dr = i1 - x, r - i2
            if size > MAX_LEN:
                break
            if b[j1 - dx:j1] != a[x:i1] or b[j2:j2 + dr] != a[i2:r]:
                continue
            w, z = a[x:r], b[j1 - dx:j2 + dr]
            if not _WORDISH.fullmatch(w) or not _WORDISH.fullmatch(z) or _NUMBER.search(w) \
                    or w.lower().translate(_SAME) == z.lower().translate(_SAME):
                break
            if size < 3 or common(w) or any(w in t for t in known):
                continue
            seen.setdefault(w, set()).add(z)
            found[w] = (z, found.get(w, (z, 0))[1] + 1)
            break
    return {w: v for w, v in found.items() if len(seen[w]) == 1}        # 同一個寫法改成兩種，就是要看情況


def _alike(w, z):
    """讀音有多像，0～1。"""
    x, y = ("".join(Q.norm_fuzzy(Q._py(c)[0]) if _CJK.match(c) else c.lower() for c in s) for s in (w, z))
    return difflib.SequenceMatcher(None, x, y, autojunk=False).ratio()


def _auto_ok(w, z, n, known):
    """可不可以不問就直接換。一定要改成遊戲名詞：「就→都」「時候→之後」這種改法要看整句，不能每次都換。"""
    term = any(z[x:x + k] in known and z[x:x + k] not in w for k in range(3, len(z) + 1) for x in range(len(z) - k + 1))
    parts = [len(x) for x in Q.jieba.lcut(Q._t2s(w), HMM=False)]
    real = max(parts) > 2 or min(parts) > 1                 # 三字以上的成語（萬事通），或是整段都是正常的詞（先祖靈魂、攻擊近戰），可能真的有講
    return term and not real and not re.search(r"\d", w + z) and len(w) == len(z) and (len(w) >= 4 or n > 1) \
        and _alike(w, z) >= 0.77


def _read(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except Exception:                                       # noqa: BLE001
        return {}


def _flat(s):
    return re.sub(r"[\s_]+", "", s).lower()


def final_srt(d, a, out_dir=None):
    """原文庫這支影片，使用者改好的是哪一份。回傳 (路徑, 內容, 和工具字幕 a 差幾處)，找不到就是 None。
    他不一定改在輸出資料夾那份，也會另存成「<片名> 字幕_校正.srt」放在下載資料夾，所以名字裡有片名的都看：
    內容要對得上（同名的別支影片、翻譯不算），改得明顯比較少的是沒改完的那份，剩下的用最後存檔的。"""
    spots, folders = [_read(d / "資訊.json").get("字幕")], []
    if spots[0]:
        folders.append(Path(spots[0]).parent)
    if out_dir:
        o = Path(out_dir)
        folders += [o / d.name, o.parent / d.name, o]
    for f in [*folders, *PLACES]:
        try:
            spots += [x for x in f.glob("*.srt") if _flat(d.name) in _flat(x.stem) and not x.stem.endswith(NOT_FINAL)]
        except OSError:
            continue
    found = {}
    for s in {Path(x).resolve() for x in spots if x and Path(x).is_file()}:
        b = poe_archive._srt_plain(s)
        if b and (a == b or difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.7):
            found[s] = b, len(_changes(a, b)) if a != b else 0
    most = max((n for _, n in found.values()), default=0)
    best = max((s for s, (_, n) in found.items() if n * 2 >= most), key=lambda s: s.stat().st_mtime, default=None)
    return (best, *found[best]) if best else None


def _finished(srt, n_changes):
    """整支看完了沒。還沒看完的字幕裡有錯字，不可以拿來證明「你就是這樣寫」。"""
    side = srt.with_suffix(".確認.json")
    if side.exists():
        items = _read(side).get("items") or []
        return bool(items) and all(it.get("done") for it in items)
    return n_changes >= MIN_CHANGED


def update(vocab_path, known, out_dir=None, archive=None, skip_name=None):
    """重新學一次，寫好兩個檔。回傳 {"auto": 自動替換幾條, "pairs": [[聽錯的, 正確的, 影片], …（新的在前）], "videos": 看了幾支}。"""
    archive, folder = Path(archive or poe_archive.ARCHIVE), Path(vocab_path).parent
    rules_p, memory_p, skip_p = folder / RULES, folder / MEMORY, folder / SKIP
    if not archive.is_dir() or not Q.AVAILABLE or Q.jieba is None:
        return {"auto": 0, "pairs": [], "videos": 0}
    old = _read(memory_p).get("videos", {})
    common = Q.PhoneticIndex(()).is_common
    videos, clean = {}, {}
    for d in archive.iterdir():
        tool = d / "工具原始字幕.srt"
        a = poe_archive._srt_plain(tool) if tool.exists() and d.name != skip_name else ""
        final = final_srt(d, a, out_dir) if a else None
        if final is None:
            if d.name in old:
                videos[d.name] = old[d.name]                # 字幕搬走了，學過的留著
            continue
        srt, b, n = final
        if n:
            videos[d.name] = {"time": srt.stat().st_mtime, "file": str(srt),
                              "pairs": [[w, z, c] for w, (z, c) in extract(a, b, common, known).items()]}
            if _finished(srt, n):
                clean[d.name] = b.lower()
    ignore = {x.strip().lower() for x in skip_p.read_text(encoding="utf-8-sig").splitlines()} if skip_p.exists() else set()
    auto, pairs, seen = {}, [], {}
    for name, v in sorted(videos.items(), key=lambda kv: -kv[1]["time"]):       # 新的優先：寫法改變時聽最近一次的
        for w, z, c in v["pairs"]:
            key = w.lower()
            if key in ignore:
                continue
            if key in seen:
                if seen[key] != z:
                    auto.pop(key, None)                     # 兩支影片改成不同的字，就只當線索
                continue
            seen[key] = z
            pairs.append([w, z, name])
            if _auto_ok(w, z, c, known) and not any(key in t for t in clean.values()):
                auto[key] = (w, z, name)
    rows = [["流亡黯道2", "誤聽修正", "自動學習", z, "", "", w, "是", "自動學習", name] for w, z, name in auto.values()]
    head = ["遊戲", "類型", "分類", "繁體中文", "簡體中文", "英文", "誤聽寫法", "自動替換", "來源", "備註"]
    tmp = rules_p.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([head, *rows])
    os.replace(tmp, rules_p)
    tmp = memory_p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"videos": videos}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, memory_p)
    return {"auto": len(rows), "pairs": pairs, "videos": len(videos)}


def main():
    import poe_subtitle as ps
    vocab_path = BASE / "火炬和流亡詞彙庫.csv"
    v = ps.Vocab(vocab_path)
    r = update(vocab_path, v.known_terms() | v.protect, sys.argv[1] if len(sys.argv) > 1 else None)
    for name, v in _read(vocab_path.with_name(MEMORY)).get("videos", {}).items():
        print(f"{name}：{len(v['pairs'])} 組，用的是 {v.get('file', '以前學的')}")
    print(f"從 {r['videos']} 支改過的字幕學到 {len(r['pairs'])} 組寫法，其中 {r['auto']} 條會自動替換。")
    for w, z, name in r["pairs"]:
        print(f"  {w} → {z}　（{name}）")


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    main()
