# -*- coding: utf-8 -*-
"""
驗證 regression_test.py（樣本都是自製的，執行時才產生，不含真實影片）：
  python 開發工具/test_regression_test.py
"""
import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import regression_test as rt

HEAD = "遊戲,類型,分類,繁體中文,簡體中文,英文,誤聽寫法,自動替換,來源,備註\n"
RULE = "流亡黯道,誤聽修正,用語,{1},,,{0},是,測試,\n"


def words(text):
    return json.dumps([{"w": c, "s": i * .2, "e": i * .2 + .2, "p": 1.0} for i, c in enumerate(text)],
                      ensure_ascii=False).encode("utf-8")


def srt(text):
    return f"1\n00:00:00,000 --> 00:00:05,000\n{text}\n".encode("utf-8")


class RegressionTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.packs = self.dir / "學習包們"
        self.packs.mkdir()
        self.vocab = self.dir / "詞庫.csv"
        self.base = self.dir / "基準.json"
        self.set_rules()

    def set_rules(self, *rules):
        self.vocab.write_text(HEAD + "".join(RULE.format(*r) for r in rules), encoding="utf-8")

    def pack(self, name, raw, fixed, zipped=False):
        if zipped:
            with zipfile.ZipFile(self.packs / f"{name} 學習包.zip", "w") as z:
                z.writestr("原文.json", words(raw))
                z.writestr("人工版.srt", srt(fixed))
        else:
            d = self.packs / name
            d.mkdir(exist_ok=True)
            (d / "原文.json").write_bytes(words(raw))
            (d / "人工版.srt").write_bytes(srt(fixed))

    def run_tool(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rt.main([str(self.packs), "--vocab", str(self.vocab), "--baseline", str(self.base), *extra])
        return code, out.getvalue()

    def three(self):
        self.pack("甲", "今天打球燈杵很開心", "今天打囚神杵很開心", zipped=True)
        self.pack("乙", "我們去買一張地圖", "我們去買一張地圖")
        self.pack("丙", "晚上一起吃蘋果派", "晚上一起吃蘋果派")

    def numbers(self):
        return {v["名稱"]: v["字數"] for v in rt.load_baseline(self.base).values()}

    def test_better_same_worse(self):
        self.three()
        code, out = self.run_tool()
        self.assertEqual((code, self.numbers()), (0, {"甲": 2, "乙": 0, "丙": 0}), out)

        self.set_rules(("球燈杵", "囚神杵"), ("蘋果", "頻果"))     # 一條好規則、一條壞規則
        code, out = self.run_tool()
        self.assertEqual(code, 1)
        self.assertRegex(out, r"進步\s+甲\s+2 → 0（-2）")
        self.assertRegex(out, r"持平\s+乙\s+0 → 0")
        self.assertRegex(out, r"退步\s+丙\s+0 → 1（\+1）")
        self.assertIn("進步 1、持平 1、退步 1、新影片 0、失敗 0", out)
        self.assertEqual(self.numbers(), {"甲": 2, "乙": 0, "丙": 0})   # 沒加 --update 不改基準

        self.run_tool("--update")
        self.assertEqual(self.numbers(), {"甲": 0, "乙": 0, "丙": 1})
        self.assertEqual(self.run_tool()[0], 0)

    def test_failure_does_not_hide_others(self):
        self.three()
        self.run_tool()
        (self.packs / "壞的 學習包.zip").write_bytes(b"not a zip")
        code, out = self.run_tool()
        self.assertEqual(code, 2)
        self.assertRegex(out, r"失敗\s+壞的")
        self.assertIn("持平 3", out)

    def test_missing_and_replaced_packs_are_reported(self):
        self.three()
        self.run_tool()
        (self.packs / "甲 學習包.zip").unlink()
        self.pack("乙", "我們去買一張地圖", "我們去賣一張地圖")
        _, out = self.run_tool()
        self.assertIn("這次沒測到 1 支：甲", out)
        self.assertIn("不能和舊基準 0 比", out)
        self.assertEqual(self.numbers(), {"甲": 2, "乙": 1, "丙": 0})

    def test_duplicate_pack_counted_once(self):
        self.pack("甲", "今天打球燈杵", "今天打囚神杵", zipped=True)
        self.pack("甲", "今天打球燈杵", "今天打囚神杵")
        self.assertIn("新影片 1", self.run_tool()[1])

    def test_same_number_as_pack_summary(self):
        a, b = "今天打球燈杵很開心啊", "今天打囚神杵開心"
        (self.dir / "a.srt").write_bytes(srt(a))
        (self.dir / "b.srt").write_bytes(srt(b))
        self.assertIn(f"不同：{rt.count_diff(a, b)} 字", rt.poe_archive.diff_summary(self.dir / "a.srt", self.dir / "b.srt"))

    def test_does_not_touch_archive(self):
        before = rt.poe_archive.ARCHIVE.exists()
        self.three()
        self.run_tool()
        self.assertEqual(rt.poe_archive.ARCHIVE.exists(), before)


if __name__ == "__main__":
    unittest.main()
