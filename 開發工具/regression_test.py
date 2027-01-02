# -*- coding: utf-8 -*-
"""
一鍵回歸測試：用目前的詞庫把所有學習包重跑一次，確認舊影片沒有變差。
  python 開發工具/regression_test.py 學習包資料夾
資料夾裡（含子資料夾）的「學習包.zip」和已解壓縮的學習包（同時有 原文.json、人工版.srt）都會測。
數字是「與人工版不同的字數」，算法和學習包的 校正差異.txt 相同，越少越好。

第一次看到的影片會直接記成基準；已經有基準的，要加 --update（或是用 --ask 回答 y）才會更新。
基準存在 個人回歸基準.json，只留在自己電腦（不上傳，自動更新也不會覆蓋）。
不套用講稿、不跑 AI 校對，也不會寫進原文庫。個人詞庫會一起套用，和平常產生字幕時相同。
結束代碼：0＝沒有退步、1＝有退步、2＝有影片測試失敗或是無法執行。
"""
import argparse
import contextlib
import difflib
import hashlib
import io
import json
import sys
import tempfile
import time
import unicodedata
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
import poe_archive  # noqa: E402
import poe_phonetic  # noqa: E402
import poe_subtitle  # noqa: E402

BASELINE = BASE / "個人回歸基準.json"
VOCAB = BASE / "火炬和流亡詞彙庫.csv"
NEED = ("原文.json", "人工版.srt")


def missing_packages():
    """少了這些套件字數會差很多，會被誤認成退步，所以不測。"""
    out = []
    if poe_subtitle.get_converter() is None:
        out.append("opencc-python-reimplemented")
    if poe_phonetic.lazy_pinyin is None:
        out.append("pypinyin")
    if poe_phonetic.jieba is None:
        out.append("jieba")
    return out


def pack_name(path):
    """1216 學習包.zip → 1216；檔名只有「學習包」時用上層資料夾的名稱。"""
    stem = path.stem if path.is_file() else path.name
    return stem.replace("學習包", "").strip(" _-") or path.resolve().parent.name


def read_pack(path):
    """回傳 (原文.json, 人工版.srt) 的內容；不是學習包就回傳 None。"""
    if path.is_dir():
        files = [path / n for n in NEED]
        return tuple(f.read_bytes() for f in files) if all(f.is_file() for f in files) else None
    with zipfile.ZipFile(path) as z:
        if not set(NEED) <= set(z.namelist()):
            return None
        return tuple(z.read(n) for n in NEED)


def find_packs(root):
    """回傳 ([(名稱, 指紋, 原文, 人工版)], [(名稱, 錯誤)])。內容完全相同的只測一次。"""
    if root.is_file():
        paths = [root]
    else:
        paths = [root] + sorted(p for p in root.rglob("*") if p.is_dir() or p.suffix.lower() == ".zip")
    packs, errors, seen = [], [], set()
    for p in paths:
        try:
            data = read_pack(p)
        except Exception as e:                       # noqa: BLE001
            errors.append((pack_name(p), f"讀不到 {p.name}：{e}"))
            continue
        if data is None:
            continue
        key = hashlib.sha1(b"\0".join(data)).hexdigest()
        if key not in seen:
            seen.add(key)
            packs.append((pack_name(p), key, *data))
    return packs, errors


def count_diff(a, b):
    """與人工版不同的字數（和 poe_archive.diff_summary 的總字數相同）。"""
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    return sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in ops if op != "equal")


def run_pack(words, manual, vocab):
    """用目前的程式和詞庫重跑一支影片，回傳與人工版不同的字數。"""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "測試 原文.json").write_bytes(words)
        (tmp / "人工版.srt").write_bytes(manual)
        log = io.StringIO()
        archive = poe_archive.archive
        poe_archive.archive = lambda *a, **k: None   # 測試結果不可以寫進使用者的原文庫
        try:
            with contextlib.redirect_stdout(log):
                poe_subtitle.main([str(tmp / "測試 原文.json"), "--vocab", str(vocab), "--out-dir", str(tmp),
                                   "--flat", "--no-script", "--no-learn"])
        finally:
            poe_archive.archive = archive
        fixed = poe_archive._srt_plain(tmp / "人工版.srt")
        if not fixed:
            raise ValueError("人工版.srt 沒有字幕，或是不是 UTF-8 編碼")
        return count_diff(poe_archive._srt_plain(tmp / "測試 字幕.srt"), fixed)


def load_baseline(path):
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))["影片"]


def save_baseline(path, videos):
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(json.dumps({"說明": "回歸測試基準：與人工版不同的字數", "影片": videos},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def pad(text, width):
    return text + " " * max(0, width - sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text))


def main(argv=None):
    ap = argparse.ArgumentParser(description="用學習包做回歸測試")
    ap.add_argument("folder", nargs="?", help="放學習包的資料夾（或是單一個學習包.zip）；沒填會詢問")
    ap.add_argument("--update", action="store_true", help="把這次的結果存成新的基準")
    ap.add_argument("--ask", action="store_true", help="結果和基準不同時，詢問要不要更新基準")
    ap.add_argument("--baseline", type=Path, default=BASELINE, help="基準檔位置")
    ap.add_argument("--vocab", type=Path, default=VOCAB, help="詞庫 CSV 路徑")
    args = ap.parse_args(argv)

    missing = missing_packages()
    if missing:
        print(f"缺少套件：{'、'.join(missing)}。請先雙擊「一鍵安裝並啟動.bat」安裝，再重新測試。")
        return 2
    folder = args.folder or input("請把放學習包的資料夾拖進這個視窗，再按 Enter：")
    root = Path(folder.strip().strip('"'))
    if not folder.strip() or not root.exists():
        print(f"找不到資料夾：{folder}")
        return 2
    try:
        baseline = load_baseline(args.baseline)
    except Exception as e:                           # noqa: BLE001
        print(f"基準檔讀不出來（{e}），沒有做任何更動：{args.baseline}")
        return 2

    packs, errors = find_packs(root)
    if not packs and not errors:
        print(f"這個資料夾裡沒有學習包（要同時有 原文.json 和 人工版.srt）：{root}")
        return 2

    print(f"字幕工具 v{poe_subtitle.VERSION}　回歸測試：{len(packs)} 支影片（數字＝與人工版不同的字數，越少越好）\n")
    found = {key for _, key, _, _ in packs}
    tally = dict.fromkeys(("進步", "持平", "退步", "新影片"), 0)
    new, changed = {}, {}
    for name, key, words, manual in packs:
        try:
            now = run_pack(words, manual, args.vocab)
        except (Exception, SystemExit) as e:         # 一支失敗不影響其他支
            errors.append((name, f"{type(e).__name__}：{e}"))
            continue
        entry = {"名稱": name, "字數": now, "版本": poe_subtitle.VERSION, "日期": time.strftime("%Y-%m-%d")}
        if key in baseline:
            old = baseline[key]["字數"]
            status = "進步" if now < old else "退步" if now > old else "持平"
            detail = f"{old} → {now}" + (f"（{now - old:+d}）" if now != old else "")
            if now != old:
                changed[key] = entry
        else:
            status, detail = "新影片", f"{now}（已記成基準）"
            new[key] = entry
            stale = [k for k, v in baseline.items() if v["名稱"] == name and k not in found]
            if stale:
                detail = f"{now}（學習包內容換過，不能和舊基準 {baseline[stale[0]]['字數']} 比，已重新記成基準）"
                for k in stale:
                    del baseline[k]
        tally[status] += 1
        print(f"{pad({'進步': '○', '退步': '✗'}.get(status, '－') + ' ' + status, 10)}{pad(name, 28)}  {detail}", flush=True)

    for name, why in errors:
        print(f"{pad('！ 失敗', 10)}{pad(name, 28)}  {why}")
    failed = {name for name, _ in errors}
    absent = [v["名稱"] for k, v in baseline.items() if k not in found and v["名稱"] not in failed]
    print("\n" + "、".join(f"{k} {v}" for k, v in tally.items()) + f"、失敗 {len(errors)}")
    if absent:
        print(f"注意：基準裡有、這次沒測到 {len(absent)} 支：{'、'.join(absent)}")
    if tally["退步"]:
        print("有影片退步，更新詞庫前請先檢查這次加的規則。")

    update = args.update
    if changed and args.ask and not update:
        update = input("\n要把這次的結果存成新的基準嗎？（y＝更新，直接按 Enter＝不更新）").strip().lower() == "y"
    if update:
        new.update(changed)
    if new:
        baseline.update(new)
        save_baseline(args.baseline, baseline)
    if changed:
        print("基準已更新。" if update else "已有的基準沒有更動。")
    return 2 if errors else 1 if tally["退步"] else 0


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
