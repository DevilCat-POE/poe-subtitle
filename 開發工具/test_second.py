# -*- coding: utf-8 -*-
"""
驗證「另一個模型再聽一次」（不用顯示卡、不叫 AI）：
  python 開發工具/test_second.py
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import poe_claude  # noqa: E402
import poe_second  # noqa: E402
import poe_subtitle as ps  # noqa: E402

HEAD = "遊戲,類型,分類,繁體中文,簡體中文,英文,誤聽寫法,自動替換,來源,備註\n"


def cues(*texts, t0=0):
    return [{"start": t0 + i * 2.0, "end": t0 + i * 2.0 + 1.9, "text": t} for i, t in enumerate(texts)]


def words(text):
    return [{"w": c, "s": i * .3, "e": i * .3 + .3, "p": 1.0} for i, c in enumerate(text)]


class CompareTest(unittest.TestCase):
    def test_only_different_lines(self):
        a = cues("單手劍什麼賣糖之刃", "今天天氣很好", "抗性變成31%")
        b = cues("單手劍什麼埋藏之刃今天 天氣很好", "抗性變成34%")          # 斷句不一樣也要對得到
        self.assertEqual(poe_second.compare(a, b), {0: "單手劍什麼埋藏之刃", 2: "抗性變成34%"})

    def test_missing_intro_is_ignored(self):
        a = cues("大家好我是惡魔貓", "今天講侍從", t0=71)
        b = cues("你要有暴擊才玩啊", "不要亂換啊") + cues("大家好我是惡魔貓", "今天講是從", t0=71)
        self.assertEqual(poe_second.compare(a, b), {1: "今天講是從"})
        self.assertEqual(poe_second.compare([], b), {})
        self.assertEqual(poe_second.compare(a, []), {})


class FlowTest(unittest.TestCase):
    def go(self, second, model=True, source="片.mp4", extra=(), doubts=()):
        """跑完整流程，回傳 (給 Claude 的字幕提示, 用過的辨識設定, 畫面訊息)。"""
        used, prompts = [], []

        def fake(media, args, prompt):
            used.append((args.model, args.device))
            if len(used) > 1 or Path(source).suffix == ".json":
                if isinstance(second, Exception):
                    raise second
                return words(second), "", []
            return words("單手劍什麼賣糖之刃"), "", []
        real = poe_claude.review

        def review(*a, **k):
            return real(*a, **{**k, "ask_fn": lambda p: prompts.append(p) or '{"fix":[],"doubt":[]}'})
        with tempfile.TemporaryDirectory() as t, contextlib.redirect_stdout(io.StringIO()) as out:
            t = Path(t)
            (t / "詞庫.csv").write_text(HEAD, encoding="utf-8")
            (t / "片.mp4").write_bytes(b"")
            (t / "片 原文.json").write_text(json.dumps(words("單手劍什麼賣糖之刃")), encoding="utf-8")
            (t / "模型").mkdir()
            if model:
                (t / "模型" / "model.bin").write_bytes(b"")
            with mock.patch.object(ps, "transcribe", fake), mock.patch.object(ps.poe_archive, "archive"), \
                    mock.patch.object(poe_second, "MODEL", t / "模型"), mock.patch.object(poe_claude, "review", review), \
                    mock.patch.object(poe_claude, "find_exe", lambda: "claude"), \
                    mock.patch.object(ps.poe_proof, "find_doubts", lambda *a, **k: (list(doubts), True)):
                ps.main([str(t / source), "--vocab", str(t / "詞庫.csv"), "--out-dir", str(t), "--flat", "--no-learn", "--ai-claude",
                         *(x.replace("@", str(t)) for x in extra)])
                self.assertTrue((t / "片 字幕.srt").exists())
        return prompts[0], used, out.getvalue()

    def test_second_hearing_reaches_claude(self):
        prompt, used, out = self.go("單手劍什麼埋藏之刃")
        self.assertIn("〔另一次聽到：單手劍什麼埋藏之刃〕", prompt)
        self.assertEqual(used[1][1], "cuda")                     # 不可以退回 CPU，會聽好幾個小時
        self.assertIn("兩次聽到不一樣的有 1 句", out)

    def test_works_without_it(self):
        for kw in (dict(second=RuntimeError("顯示卡記憶體不夠")), dict(second="", model=False), dict(second="", extra=["--no-second"]),
                   dict(second="單手劍什麼埋藏之刃", source="片 原文.json")):
            with self.subTest(kw):
                self.assertNotIn("另一次聽到", self.go(**kw)[0])

    def test_reused_words_need_the_video(self):
        prompt, used, _ = self.go("單手劍什麼埋藏之刃", source="片 原文.json", extra=["--audio", "@/片.mp4"])
        self.assertIn("〔另一次聽到：單手劍什麼埋藏之刃〕", prompt)
        self.assertEqual(len(used), 1)

    def test_same_hearing_without_other_wording_is_not_asked(self):
        d = [(0, [], "怪怪的")]
        self.assertIn("待確認 0 項", self.go("單手劍什麼賣糖之刃", doubts=d)[2])
        self.assertIn("待確認 1 項", self.go("單手劍什麼賣糖之刃", doubts=[(0, ["單手劍什麼埋藏之刃"], "")])[2])
        self.assertIn("待確認 1 項", self.go("單手劍什麼埋藏之刃", doubts=d)[2])     # 兩次聽到不一樣的照問
        self.assertIn("待確認 1 項", self.go("", model=False, doubts=d)[2])           # 沒有再聽一次就照舊


if __name__ == "__main__":
    unittest.main()
