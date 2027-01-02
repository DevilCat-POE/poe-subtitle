# -*- coding: utf-8 -*-
"""量「第二個模型聽到的」對 Claude 校對有沒有幫助（在使用者電腦上跑，只存字幕文字）：
python second_test.py <原文庫> <第二模型資料夾> <輸出資料夾> <片名> [none|模型名稱…]"""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import poe_archive  # noqa: E402
import poe_claude  # noqa: E402
import poe_second  # noqa: E402
import poe_subtitle as ps  # noqa: E402

poe_archive.archive = lambda *a, **k: None


def run(words, name, claude=None):
    """跑一次流程但不叫 AI，回傳字幕；claude 給的話，在 AI 校對那一步換成它。"""
    keep, confirm = {}, __import__("poe_confirm")
    build, review = confirm.build, poe_claude.review
    confirm.build = lambda cues, *a, **k: (keep.update(cues=[dict(c) for c in cues]), build(cues, *a, **k))[1]
    poe_claude.review = claude or review
    try:
        with tempfile.TemporaryDirectory() as t, contextlib.redirect_stdout(io.StringIO()):
            shutil.copy(words, Path(t) / f"{name} 原文.json")
            ps.main([str(Path(t) / f"{name} 原文.json"), "--vocab", str(ROOT / "火炬和流亡詞彙庫.csv"), "--out-dir", t, "--flat",
                     "--no-script", "--no-learn", *(["--ai-claude"] if claude else [])])
    finally:
        confirm.build, poe_claude.review = build, review
    return keep["cues"]


def main():
    archive, second, out, name = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
    out.mkdir(parents=True, exist_ok=True)
    words = archive / name / "原文.json"
    for model in sys.argv[5:] or ["none"]:
        other = None if model == "none" else run(second / model / f"{name} 原文.json", name)
        got, real = {}, poe_claude.review

        def spy(cues, *a, **k):
            got["cues0"] = [dict(c) for c in cues]
            got["heard"] = poe_second.compare(cues, other) if other else {}
            t = time.time()
            r = real(cues, *a, heard=got["heard"], **{**k, "progress": lambda *_: None})
            got.update(sec=time.time() - t, result=r, cues1=[dict(c) for c in cues])
            raise RuntimeError("測試到這裡就好")                     # 後面不用再叫別的 AI
        run(words, name, spy)
        (out / f"{name}＋{model}.json").write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
        r = got.get("result")
        print(name, model, "失敗" if not r else f"改 {len(r[0])} 建議 {len(r[1])} 可疑 {len(r[2])}", f"另一次不同 {len(got['heard'])} 句", round(got.get("sec", 0)), "秒", flush=True)


if __name__ == "__main__":
    main()
