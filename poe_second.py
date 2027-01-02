# -*- coding: utf-8 -*-
"""第二個辨識模型再聽一次：兩邊聽到不一樣的地方，就是最可能聽錯的地方。

辨識聽錯的字常常讀起來很通順（30%→34%、第二套→第二團），只看文字的 AI 找不出來；另一個模型會錯在別的地方，
所以拿它聽到的給 Claude 校對參考。它自己整體沒有比較準，不可以直接拿來取代。

模型放在字幕工具旁邊的「個人模型」資料夾（faster-whisper 格式），沒有放就不會用到。只有用 Claude 校對時才會多聽這一次。
"""
import contextlib
import copy
import difflib
import io
import re
import sys
import threading
import time
from pathlib import Path

MODEL = Path(__file__).resolve().parent / "個人模型"


def available():
    return (MODEL / "model.bin").is_file()


def listen(media, args, prompt, transcribe):
    """用另一個模型再聽一次，回傳逐字結果。只用顯示卡：改用 CPU 要聽好幾個小時，寧可不聽。"""
    a = copy.copy(args)
    a.model, a.device, a.gpu_only = str(MODEL), "cuda", True
    stop, t0, real = threading.Event(), time.time(), sys.stdout

    def tick():
        while not stop.wait(10):
            print(f"換另一個模型再聽一次，已經 {time.time() - t0:.0f} 秒", file=real, flush=True)
    print("換另一個模型再聽一次，已經 0 秒", flush=True)
    threading.Thread(target=tick, daemon=True).start()
    try:
        with contextlib.redirect_stdout(io.StringIO()):       # 裡面的辨識進度不要印，不然進度條會從頭再跑一次
            return transcribe(media, a, prompt)[0]
    finally:
        stop.set()


def _flat(s):
    return re.sub(r"[\s，。、？！,.?!]+", "", s)


def compare(cues, other):
    """另一份字幕 other 聽到的字，對到 cues 的每一句。回傳 {第幾句: 另一邊聽到的整句}，只有不一樣的才列。"""
    if not cues:
        return {}
    lo, hi = cues[0]["start"] - 1, cues[-1]["end"] + 1      # 片頭片尾只有一邊有字幕時，不要硬湊
    a, own = "", []
    for i, c in enumerate(cues):
        t = _flat(c["text"])
        a += t
        own += [i] * len(t)
    b = "".join(_flat(c["text"]) for c in other if lo < c["start"] < hi)
    if not a or not b:
        return {}
    out, diff = [""] * len(cues), set()
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a.lower(), b.lower(), autojunk=False).get_opcodes():
        if op == "equal":
            for k in range(i1, i2):
                out[own[k]] += b[j1 + k - i1]
            continue
        hit = sorted({own[min(k, len(own) - 1)] for k in range(i1, max(i2, i1 + 1))})
        diff.update(hit)
        out[hit[0]] += b[j1:j2]
    size = [len(_flat(c["text"])) for c in cues]
    return {i: out[i] for i in sorted(diff) if out[i] and len(out[i]) <= size[i] * 2 + 4}     # 差太長＝那一段沒對齊
