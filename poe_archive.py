"""原文庫與學習包。

1. 原文庫：每次辨識完，把「原文.json」「工具產生的字幕.srt」（有講稿的話連講稿）
   自動存一份到字幕工具資料夾裡的 原文庫\\<檔名>\\。自動更新不會動到這個資料夾。
2. 學習包：把你人工改好的 SRT 拖進字幕工具，工具會從原文庫找出同一支影片的原文
   （比對字幕內容，檔名不同也找得到），在輸出資料夾產生「<檔名> 學習包.zip」：
   裡面有人工版 SRT、原文.json、工具原始字幕、講稿。把這一個 zip 丟給 Claude 就好。
"""
import json
import re
import shutil
import time
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
ARCHIVE = BASE / "原文庫"
_KEEP = re.compile(r"[一-鿿A-Za-z0-9%]")


def _norm(text):
    return "".join(_KEEP.findall(text)).lower()


def _grams(text, n=3):
    t = _norm(text)
    return {t[i:i + n] for i in range(len(t) - n + 1)}


def _safe(name):
    return re.sub(r'[\\/:*?"<>|]', "_", name).strip() or "未命名"


def archive(stem, json_path=None, srt_path=None, script_path=None, info=None):
    """把這次的原文、工具字幕、講稿存進原文庫。失敗不影響產生字幕。"""
    try:
        d = ARCHIVE / _safe(stem)
        d.mkdir(parents=True, exist_ok=True)
        if json_path and Path(json_path).exists():
            shutil.copy2(json_path, d / "原文.json")
        if srt_path and Path(srt_path).exists():
            shutil.copy2(srt_path, d / "工具原始字幕.srt")
        if script_path and Path(script_path).exists():
            shutil.copy2(script_path, d / "講稿.txt")
        (d / "資訊.json").write_text(json.dumps(
            {"影片": stem, "時間": time.strftime("%Y-%m-%d %H:%M"), **(info or {})}, ensure_ascii=False), encoding="utf-8")
        return d
    except Exception as e:                       # noqa: BLE001
        print(f"提醒：存進原文庫失敗（{e}），不影響字幕。")
        return None


def _json_text(p):
    try:
        return "".join(w.get("w", "") for w in json.loads(Path(p).read_text(encoding="utf-8")))
    except Exception:                            # noqa: BLE001
        return ""


def find_match(srt_text, exclude=None):
    """在原文庫找和這份字幕內容最像的影片。回傳 (資料夾, 相似度 0～1)；找不到回傳 (None, 0)。"""
    if not ARCHIVE.exists():
        return None, 0.0
    g = _grams(srt_text)
    if len(g) < 30:
        return None, 0.0
    best, score = None, 0.0
    for d in ARCHIVE.iterdir():
        j = d / "原文.json"
        if not j.exists() or (exclude and d.resolve() == Path(exclude).resolve()):
            continue
        h = _grams(_json_text(j))
        if not h:
            continue
        s = len(g & h) / len(g)                  # 人工版的字有多少比例出現在原文裡
        if s > score:
            best, score = d, s
    return (best, score) if score >= 0.5 else (None, score)


def _srt_plain(path):
    try:
        s = Path(path).read_text(encoding="utf-8-sig").replace("\r", "")
    except Exception:                            # noqa: BLE001
        return ""
    out = []
    for blk in re.split(r"\n\s*\n", s.strip()):
        lines = blk.split("\n")
        k = next((i for i, x in enumerate(lines) if "-->" in x), None)
        if k is not None:
            out.append("".join(lines[k + 1:]))
    return re.sub(r"\s", "", "".join(out))


def diff_summary(tool_srt, manual_srt):
    """工具原始字幕 vs 人工版：列出每一處改動（含前後文、出現次數），給 Claude 快速學規則用。"""
    import collections
    import difflib
    a, b = _srt_plain(tool_srt), _srt_plain(manual_srt)
    if not a or not b:
        return ""
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    changes = collections.OrderedDict()
    total = 0
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        total += max(i2 - i1, j2 - j1)
        key = (a[i1:i2], b[j1:j2])
        if key not in changes:
            changes[key] = [0, f"{a[max(0, i1 - 6):i1]}[{a[i1:i2]}→{b[j1:j2]}]{a[i2:i2 + 6]}"]
        changes[key][0] += 1
    lines = [f"與工具原始字幕不同：{total} 字，{len(changes)} 種改動，相似度 {sm.ratio():.3f}", ""]
    for (_, _), (n, ctx) in sorted(changes.items(), key=lambda kv: -kv[1][0]):
        lines.append(f"{n}×  {ctx}")
    return "\n".join(lines) + "\n"


def _made_with(d):
    """當初產生字幕時的版本、詞庫、關鍵字，量成效時才知道是用什麼條件做的（舊的原文庫沒有記，就不寫）。"""
    try:
        info = json.loads((d / "資訊.json").read_text(encoding="utf-8"))
    except Exception:                            # noqa: BLE001
        return ""
    return "".join(f"產生字幕時的{k}：{info[k] or '（沒有填）'}\n" for k in ("版本", "詞庫規則數", "關鍵字", "AI 校對") if k in info)


def make_pack(manual_srt, srt_text, out_dir, script_path=None, version=""):
    """人工改好的 SRT → 學習包 zip。找不到原文就回傳 None。"""
    d, score = find_match(srt_text)
    if d is None:
        return None, score
    out = Path(out_dir) / f"{Path(manual_srt).stem} 學習包.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(manual_srt, "人工版.srt")
        for name in ("原文.json", "工具原始字幕.srt", "講稿.txt"):
            if (d / name).exists():
                z.write(d / name, name)
        if script_path and Path(script_path).exists() and not (d / "講稿.txt").exists():
            z.write(script_path, "講稿.txt")
        if (d / "工具原始字幕.srt").exists():
            summ = diff_summary(d / "工具原始字幕.srt", manual_srt)
            if summ:
                z.writestr("校正差異.txt", summ)
        z.writestr("說明.txt", f"影片：{d.name}\n原文吻合度：{score:.0%}\n字幕工具 v{version}\n"
                               f"產生時間：{time.strftime('%Y-%m-%d %H:%M')}\n" + _made_with(d))
    return out, score
