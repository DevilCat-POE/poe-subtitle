# -*- coding: utf-8 -*-
"""
測 AI 校對的效果：同一批學習包，比較「只用詞庫」和「加上 AI 校對」與人工版不同的字數（會用到你的 AI 金鑰和額度）。
  python 開發工具/ai_test.py 學習包資料夾
  python 開發工具/ai_test.py 學習包資料夾 --old 舊版的poe_proof.py     同時和舊版 AI 校對比較
AI 每次的回答會有一點不同，所以只列數字，不存成回歸基準。
"""
import argparse
import contextlib
import importlib.util
import io
import inspect
import sys
import tempfile
from pathlib import Path

import regression_test as rt
import poe_archive
import poe_proof
import poe_subtitle


def load_old(path):
    spec = importlib.util.spec_from_file_location("old_proof", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def run(cues, vocab, script=None, provider=None, **kw):
        ok = inspect.signature(mod.proofread).parameters
        r = mod.proofread(cues, vocab, script, provider, **{k: v for k, v in kw.items() if k in ok})
        return r if len(r) == 3 else (*r, False)
    return run


def run_once(name, words, manual, vocab, proof=None):
    """proof=None 只用詞庫；否則用指定的 AI 校對。回傳 (與人工版不同的字數, AI 有沒有看完)。"""
    status = []

    def call(*a, **k):
        r = proof(*a, **k)
        status.append(bool(r[0] or r[1] or r[2]))
        return r
    keep = poe_proof.proofread, poe_archive.archive
    poe_archive.archive = lambda *a, **k: None       # 測試結果不可以寫進使用者的原文庫
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / f"{name} 原文.json").write_bytes(words)
            (tmp / "人工版.srt").write_bytes(manual)
            argv = [str(tmp / f"{name} 原文.json"), "--vocab", str(vocab), "--out-dir", str(tmp), "--flat", "--no-script", "--no-learn"]
            if proof:
                poe_proof.proofread = call
                argv.append("--ai-proof")
            with contextlib.redirect_stdout(io.StringIO()):
                poe_subtitle.main(argv)
            n = rt.count_diff(poe_archive._srt_plain(tmp / f"{name} 字幕.srt"), poe_archive._srt_plain(tmp / "人工版.srt"))
    finally:
        poe_proof.proofread, poe_archive.archive = keep
    return n, all(status) if proof else True


def main(argv=None):
    ap = argparse.ArgumentParser(description="測 AI 校對的效果")
    ap.add_argument("folder", type=Path)
    ap.add_argument("--old", type=Path, help="要比較的舊版 poe_proof.py")
    ap.add_argument("--vocab", type=Path, default=rt.VOCAB)
    args = ap.parse_args(argv)
    modes = [("只用詞庫", None)] + ([("舊版 AI", load_old(args.old))] if args.old else []) + [("新版 AI", poe_proof.proofread)]
    packs, errors = rt.find_packs(args.folder)
    print("與人工版不同的字數，越少越好")
    for name, _, words, manual in packs:
        cells = []
        for label, proof in modes:
            n, ok = run_once(name, words, manual, args.vocab, proof)
            cells.append(f"{label} {n}" + ("" if ok else "（AI 沒有回應，不算數）"))
        print(f"{rt.pad(name, 24)}" + "　".join(cells), flush=True)
    for name, why in errors:
        print(f"{name}：{why}")


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    main()
