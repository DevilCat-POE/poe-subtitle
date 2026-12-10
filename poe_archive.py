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


def archive(stem, json_path=None, srt_path=None, script_path=None):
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
            {"影片": stem, "時間": time.strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False), encoding="utf-8")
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
        z.writestr("說明.txt", f"影片：{d.name}\n原文吻合度：{score:.0%}\n字幕工具 v{version}\n"
                               f"產生時間：{time.strftime('%Y-%m-%d %H:%M')}\n")
    return out, score
