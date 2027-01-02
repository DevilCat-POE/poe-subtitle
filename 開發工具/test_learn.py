# -*- coding: utf-8 -*-
"""
驗證自動學習（樣本自製）：
  python 開發工具/test_learn.py
"""
import contextlib
import csv
import io
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import poe_learn  # noqa: E402
import poe_phonetic  # noqa: E402
import poe_subtitle as ps  # noqa: E402

HEAD = "遊戲,類型,分類,繁體中文,簡體中文,英文,誤聽寫法,自動替換,來源,備註\n"
KNOWN = {"邪眼之冠", "先祖戰吼", "水井之心"}
FILL = ["今天天氣真的很好", "我們等一下去吃晚餐", "這個地方我常常來", "大家記得按讚訂閱", "明天早上再來看看"]


def srt(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{i}\n{ps.fmt_srt(i * 2)} --> {ps.fmt_srt(i * 2 + 1.9)}\n{t}\n\n"
                            for i, t in enumerate(lines, 1)), encoding="utf-8")


@unittest.skipUnless(poe_phonetic.AVAILABLE and poe_phonetic.jieba, "需要 pypinyin 和 jieba")
class LearnTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name)
        self.vocab = self.base / "詞庫.csv"
        self.vocab.write_text(HEAD, encoding="utf-8")
        self.downloads = self.base / "下載"
        p = unittest.mock.patch.object(poe_learn, "PLACES", [self.downloads])
        p.start()
        self.addCleanup(p.stop)

    def video(self, name, tool, final, done=True):
        srt(self.base / "原文庫" / name / "工具原始字幕.srt", FILL + tool)
        out = self.base / "字幕" / name / f"{name} 字幕.srt"
        srt(out, FILL + final)
        out.with_suffix(".確認.json").write_text(json.dumps({"items": [{"done": done}]}), encoding="utf-8")
        return out

    def learn(self, **kw):
        r = poe_learn.update(self.vocab, KNOWN, self.base / "字幕" / "新片", self.base / "原文庫", **kw)
        with open(self.base / poe_learn.RULES, encoding="utf-8-sig", newline="") as f:
            return {x["誤聽寫法"]: x["繁體中文"] for x in csv.DictReader(f)}, {w: z for w, z, _ in r["pairs"]}

    def test_game_term_becomes_rule(self):
        self.video("A", ["頭盔用節點之冠"], ["頭盔用邪眼之冠"])
        auto, pairs = self.learn()
        self.assertEqual(auto, {"節點之冠": "邪眼之冠"})
        self.assertEqual(pairs, auto)
        self.assertEqual(ps.Vocab(self.vocab).auto["節點之冠"][0], "邪眼之冠")      # 工具真的會讀到

    def test_wording_change_is_only_a_hint(self):
        self.video("A", ["這次的CP值不高"], ["這隻的CP值不高"])
        auto, pairs = self.learn()
        self.assertEqual(auto, {})
        self.assertTrue(pairs)

    def test_changing_back_forgets(self):
        self.video("A", ["頭盔用節點之冠"], ["頭盔用邪眼之冠"])
        self.assertTrue(self.learn()[0])
        self.video("A", ["頭盔用節點之冠"], ["頭盔用節點之冠"])
        self.assertEqual(self.learn(), ({}, {}))

    def test_kept_in_finished_video_blocks_rule(self):
        self.video("A", ["頭盔用節點之冠"], ["頭盔用邪眼之冠"])
        b = ["這裡真的是節點之冠喔", "他說水晶之星"]
        self.video("B", b, [b[0], "他說水井之心"], done=False)          # 還沒看完的不算
        self.assertIn("節點之冠", self.learn()[0])
        self.video("B", b, [b[0], "他說水井之心"])
        self.assertNotIn("節點之冠", self.learn()[0])

    def test_skip_list_and_moved_files(self):
        out = self.video("A", ["頭盔用節點之冠"], ["頭盔用邪眼之冠"])
        self.learn()
        out.unlink()
        self.assertIn("節點之冠", self.learn()[0])                      # 字幕搬走也不會忘記
        (self.base / poe_learn.SKIP).write_text("節點之冠\n", encoding="utf-8")
        self.assertEqual(self.learn(), ({}, {}))

    def test_other_video_with_same_name_is_ignored(self):
        self.video("A", ["頭盔用節點之冠"], ["頭盔用邪眼之冠"])
        srt(self.base / "字幕" / "A" / "A 字幕.srt", ["完全是另外一支影片", "講的東西都不一樣", "所以不可以拿來學"])
        self.assertEqual(self.learn(), ({}, {}))

    def test_recorded_location_is_used(self):
        out = self.video("A", ["頭盔用節點之冠"], ["頭盔用邪眼之冠"])
        new = self.base / "別的地方" / "改好的.srt"
        new.parent.mkdir()
        out.rename(new)
        (self.base / "原文庫" / "A" / "資訊.json").write_text(json.dumps({"字幕": str(new)}), encoding="utf-8")
        self.assertIn("節點之冠", self.learn()[0])

    def test_corrected_copy_in_downloads_wins(self):
        out = self.video("A 片", ["頭盔用節點之冠", "他說水晶之星", "三"], ["頭盔用節點之冠", "他說水晶之星", "四"])
        good = self.downloads / "A_片_字幕_校正 (1).srt"
        srt(good, FILL[:3] + ["大家記得按讚追蹤", "明天晚上再來看看", "頭盔用邪眼之冠", "他說水井之心", "三"])
        srt(self.downloads / "別支 字幕_校正.srt", FILL + ["頭盔用先祖戰吼", "他說先祖戰吼", "三"])
        self.assertEqual(self.learn()[0], {"節點之冠": "邪眼之冠", "水晶之星": "水井之心"})
        os.utime(out, (2e9, 2e9))                                         # 後來又開過沒改完的那份，也不會拿錯
        self.assertIn("節點之冠", self.learn()[0])
        srt(good.with_name("A 片 English.srt"), ["This is a translation"] * 9)
        self.assertIn("節點之冠", self.learn()[0])

    def test_real_words_are_only_a_hint(self):
        self.video("A", ["這是攻擊近戰的寶石"], ["這是攻擊戰吼的寶石"])
        with unittest.mock.patch.dict(globals(), KNOWN=KNOWN | {"攻擊戰吼"}):
            auto, pairs = self.learn()
        self.assertEqual(auto, {})
        self.assertTrue(pairs)

    def test_numbers_are_not_learned(self):
        self.video("A", ["這個傷害是九十八趴"], ["這個傷害是九十趴"])
        self.video("B", ["增加100的機率"], ["增加一般的機率"])
        self.assertEqual(self.learn(), ({}, {}))

    def test_command_line(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            sys.argv = ["poe_learn.py", str(self.base)]
            with unittest.mock.patch.object(poe_learn, "update", return_value={"auto": 0, "pairs": [["甲", "乙", "A"]], "videos": 1}):
                poe_learn.main()
        self.assertIn("甲 → 乙", out.getvalue())


if __name__ == "__main__":
    unittest.main()
