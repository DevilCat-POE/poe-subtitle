# -*- coding: utf-8 -*-
"""
驗證 YouTube 時間軸（樣本自製，AI 用假的回答，不需要金鑰）：
  python 開發工具/test_chapters.py
"""
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import poe_chapters as C  # noqa: E402
import poe_translate as T  # noqa: E402


def stamp(s):
    return f"{int(s) // 3600:02d}:{int(s) // 60 % 60:02d}:{int(s) % 60:02d},{int(s % 1 * 1000):03d}"


def cues(n, step=5.0, first=0.0):
    return [{"id": i + 1, "time": f"{stamp(first + i * step)} --> {stamp(first + i * step + step - 0.5)}",
             "zh": f"第{i + 1}句"} for i in range(n)]


def reply(*rows):
    return json.dumps({"chapters": [{"id": i, "title": t} for i, t in rows]}, ensure_ascii=False)


class Fake:
    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def run(cs, *answers):
    fake = Fake(*answers)
    got = C.make_chapters(cs, [], "測試", fake, progress=lambda s: None, wait=lambda s: None)
    return got, fake


class ChapterTest(unittest.TestCase):
    def test_times_come_from_cues_and_first_is_zero(self):
        got, _ = run(cues(60, first=3.3), reply((2, "開場"), (20, "碑牌"), (40, "打法")))
        self.assertEqual(C.to_text(got), "0:00 開場\n1:38 碑牌\n3:18 打法")

    def test_close_ones_merge_and_keep_longer_title(self):
        got, _ = run(cues(60), reply((1, "開場"), (20, "過場"), (21, "碑牌"), (40, "打法"), (60, "結尾")))
        self.assertEqual(got, [(0, "開場"), (95, "碑牌"), (195, "打法")])

    def test_long_video_merges_under_30_seconds(self):
        cs = cues(120)                                             # 10 分鐘
        got, _ = run(cs, reply((1, "開場"), (40, "大師"), (43, "停屍間"), (80, "打法")))
        self.assertEqual(got, [(0, "開場"), (195, "停屍間"), (395, "打法")])

    def test_unknown_id_and_order(self):
        got, _ = run(cues(60), reply((40, "打法"), (999, "亂編"), (1, "開場"), (20, "碑牌")))
        self.assertEqual([t for _, t in got], ["開場", "碑牌", "打法"])

    def test_long_title_is_asked_again(self):
        long = "這個標題真的寫得太長了應該要縮短"
        got, fake = run(cues(60), reply((1, "開場"), (20, long), (40, "打法")),
                        reply((1, "開場"), (20, "碑牌"), (40, "打法")))
        self.assertIn(long, fake.prompts[1])
        self.assertEqual(got[1], (95, "碑牌"))

    def test_too_few_asked_again(self):
        got, fake = run(cues(60), reply((1, "開場")), reply((1, "開場"), (20, "碑牌"), (40, "打法")))
        self.assertEqual((len(got), len(fake.prompts)), (3, 2))

    def test_long_stream_is_split(self):
        cs = cues(C.PART * 2)
        got, fake = run(cs, reply((1, "甲"), (900, "乙")), reply((C.PART + 1, "丙"), (4000, "丁")))
        self.assertEqual([t for _, t in got], ["甲", "乙", "丙", "丁"])
        self.assertTrue(C.to_text(got).splitlines()[-1].startswith("5:33:15 "))

    def test_retry_then_ok_and_bad_key_stops(self):
        ok = reply((1, "開場"), (20, "碑牌"), (40, "打法"))
        got, _ = run(cues(60), "不是 JSON", urllib.error.HTTPError("u", 503, "", {}, None), ok)
        self.assertEqual(len(got), 3)
        with self.assertRaisesRegex(RuntimeError, "金鑰無效"):
            run(cues(60), urllib.error.HTTPError("u", 401, "", {}, None))

    def test_titles(self):
        self.assertEqual(C.clean_title("1:23 碑牌或者地圖。"), "碑牌或是地圖")
        self.assertEqual(C.clean_title("2. 碑牌"), "碑牌")
        self.assertEqual(C.clean_title("0.5更新重點"), "0.5更新重點")
        self.assertEqual(C.title_len("POE2 碑牌詞綴"), 6)

    def test_first_number_and_output_folder(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "1227 深淵 字幕.srt"
            p.write_text("4\n00:00:59,000 --> 00:01:00,000\n嗨\n", encoding="utf-8")
            self.assertEqual(C.first_number(p), 4)
            self.assertEqual(T.out_folder(p, d), ("1227 深淵", Path(d) / "1227 深淵"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
