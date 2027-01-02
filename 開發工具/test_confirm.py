# -*- coding: utf-8 -*-
"""
驗證逐項確認：整理選項、套用、備份、覆蓋 SRT（樣本自製）：
  python 開發工具/test_confirm.py
"""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import poe_confirm as pc  # noqa: E402
import poe_subtitle as ps  # noqa: E402

LINES = ["今天玩四重", "這個四重很強", "埋藏職任很痛", "謝謝大家", "普通的一句"]


class ConfirmTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.srt = Path(t.name) / "v0.5 測試 字幕.srt"
        self.cues = [{"start": i * 2 + .1234, "end": i * 2 + 1.5, "text": x} for i, x in enumerate(LINES)]
        ps.write_srt(self.cues, self.srt)
        self.flags = [(0.5, "疑似遊戲名詞", "四重 → 侍從？")]
        self.issues = [(self.cues[3]["start"], "低信心", "第 4 句「謝謝大家」辨識信心低，請聽原音"),
                       (9.5, "無字幕空檔", "00:09–00:40 約 31 秒沒有字幕，請確認是否真的沒人說話")]
        self.ai = [(self.cues[2]["start"], LINES[2], "埋藏之刃很痛", "同音")]
        pc.save(self.srt, pc.build(self.cues, self.flags, self.issues, self.ai))

    def texts(self):
        return [c["text"] for c in ps.parse_srt(self.srt)]

    def test_options(self):
        d = pc.load(self.srt)
        self.assertEqual([[o["text"] for o in it["options"]] for it in d["items"]],
                         [["今天玩四重", "今天玩侍從"], ["埋藏職任很痛", "埋藏之刃很痛"], ["謝謝大家", ""]])
        self.assertEqual(d["items"][0]["options"][1]["others"], 1)
        self.assertEqual(len(d["notes"]), 1)

    def test_doubts_and_past_fixes_become_items(self):
        cs = [{"start": i * 2.0, "end": i * 2.0 + 1.9, "text": t} for i, t in enumerate(["仙奴戰王太強", "莫名其妙的怪句", "好句子"])]
        items = pc.build(cs, [], [], doubts=[(1, [], "不通")], past=[("仙奴戰王", "先祖戰吼")])["items"]
        self.assertEqual([it["text"] for it in items], ["仙奴戰王太強", "莫名其妙的怪句"])
        self.assertEqual(items[0]["options"][1]["text"], "先祖戰吼太強")
        self.assertEqual(len(items[1]["options"]), 1)                   # 猜不出來也要問

    def test_low_confidence_alone_is_not_asked_after_ai(self):
        cs = [{"start": i * 2.0, "end": i * 2.0 + 1.9, "text": t} for i, t in enumerate(["一切正常", "怪怪的字"])]
        low = [(0.0, "低信心", "信心 0.1"), (2.0, "低信心", "信心 0.1")]
        self.assertEqual(len(pc.build(cs, [], low)["items"]), 2)
        d = pc.build(cs, [], low, doubts=[(1, [], "不通")], low=False)
        self.assertEqual([it["text"] for it in d["items"]], ["怪怪的字"])
        self.assertEqual(d["items"][0]["options"][-1]["text"], "")       # 可疑又沒把握的，還是可以整句刪掉

    def test_useless_ai_guesses_are_dropped(self):
        cs = [{"start": i * 2.0, "end": i * 2.0 + 1.9, "text": t} for i, t in enumerate(["借了三嗓", "你98等下的問題", "賺了28D"])]
        items = pc.build(cs, [], [], doubts=[(0, ["借了 三嗓？"], ""), (1, ["你九十八等下的問題"], ""), (2, [], "")])["items"]
        self.assertEqual([[o["text"] for o in it["options"]][1:] for it in items], [[], ["你98等下的問題".replace("98", "90%"), "你九十八等下的問題"], []])

    def test_never_more_than_three_options(self):
        d = pc.build(self.cues, [(0.5, "疑似遊戲名詞", f"四重 → {x}？") for x in ("侍從", "試種", "視眾")], [])
        self.assertEqual(len(d["items"][0]["options"]), 3)

    def test_apply_overwrites_only_picked_lines(self):
        raw = self.srt.read_bytes()
        d = pc.apply(self.srt, [{"id": 1, "text": "今天玩侍從"}, {"id": 2, "text": "自己打的字"}])
        self.assertEqual(self.texts(), ["今天玩侍從", LINES[1], "自己打的字", LINES[3], LINES[4]])
        self.assertEqual(d["changed"], 2)
        self.assertEqual(pc.backup_path(self.srt).read_bytes(), raw)
        want = raw.decode().replace("今天玩四重", "今天玩侍從").replace(LINES[2], "自己打的字")
        self.assertEqual(self.srt.read_bytes().decode(), want)             # 時間、編號、換行都一樣
        pc.apply(self.srt, [{"id": 1, "text": LINES[0]}])                  # 改回來，備份仍是最初的原檔
        self.assertEqual(self.texts()[0], LINES[0])
        self.assertEqual(pc.backup_path(self.srt).read_bytes(), raw)

    def test_all_changes_other_lines(self):
        d = pc.apply(self.srt, [{"id": 1, "text": "今天玩侍從", "all": True}])
        self.assertEqual(self.texts()[1], "這個侍從很強")
        self.assertEqual(d["changed"], 2)

    def test_same_word_can_be_fixed_everywhere(self):
        import poe_confirm_web as web
        cs = [{"start": i * 2.0, "end": i * 2.0 + 1.9, "text": t} for i, t in
              enumerate(["所有人都在用灰字", "灰字105D", "侍從全部都用灰字", "之前很強", "之前不強", "這張灰字卡"])]
        ps.write_srt(cs, self.srt)
        pc.save(self.srt, pc.build(cs, [], [], doubts=[(0, [], ""), (3, [], ""), (5, [], "")]))
        d = pc.apply(self.srt, [{"id": 3, "text": "這張灰字卡"}, {"id": 2, "text": "今天很強"}, {"id": 1, "text": "所有人都在用灰製"}])
        self.assertEqual([it["same"] for it in web.view(self.srt, None, d)["items"]], [("灰字", "灰製", 2), None, None])   # 日常用語不提
        d = pc.apply(self.srt, [{"id": 1, "text": "所有人都在用灰製", "same": True}])
        self.assertEqual(self.texts(), ["所有人都在用灰製", "灰製105D", "侍從全部都用灰製", "今天很強", "之前不強", "這張灰字卡"])  # 確認過的不動
        self.assertIsNone(web.view(self.srt, None, d)["items"][0]["same"])

    def test_has_other(self):
        self.assertFalse(pc.has_other("我力量怎麼那麼低", ["我力量，怎麼那麼低"]))
        self.assertTrue(pc.has_other("借了三嗓", ["借了三趴"]))
        self.assertTrue(pc.has_other("提升28移動速度", []))

    def test_delete_and_restore(self):
        pc.apply(self.srt, [{"id": 3, "text": ""}])
        self.assertEqual(self.texts(), LINES[:3] + LINES[4:])
        self.assertIsNone(pc.load(self.srt)["items"][2]["now"])
        pc.apply(self.srt, [{"id": 3, "text": LINES[3]}])
        self.assertEqual(self.texts(), LINES)

    def test_keep_does_not_touch_file(self):
        raw = self.srt.read_bytes()
        d = pc.apply(self.srt, [{"id": 1, "text": LINES[0]}])
        self.assertTrue(d["items"][0]["done"])
        self.assertEqual(self.srt.read_bytes(), raw)
        self.assertFalse(pc.backup_path(self.srt).exists())

    def test_edits_from_other_software_survive(self):
        self.srt.write_text(self.srt.read_text(encoding="utf-8").replace(LINES[4], "在剪映改過"), encoding="utf-8")
        pc.apply(self.srt, [{"id": 1, "text": "今天玩侍從"}])
        self.assertEqual(self.texts()[4], "在剪映改過")

    def test_old_output_without_list(self):
        pc.side_path(self.srt).unlink()
        ps.write_review(self.srt.with_suffix(".review.txt"), [], self.flags, self.issues, "測試", (self.ai[:0], self.ai, False))
        d = pc.load(self.srt)
        self.assertEqual([it["options"][-1]["text"] for it in d["items"]], ["今天玩侍從", "埋藏之刃很痛", ""])

    def test_old_output_already_fixed_by_hand(self):
        pc.side_path(self.srt).unlink()
        ps.write_review(self.srt.with_suffix(".review.txt"), [], self.flags, self.issues, "測試", ([], self.ai, False))
        s = self.srt.read_text(encoding="utf-8")
        for a, b in ((LINES[0], "今天玩侍從"), (LINES[1], "這個侍從很強"), (LINES[2], "埋藏之刃很痛"), (LINES[3], "謝謝收看")):
            s = s.replace(a, b)
        self.srt.write_text(s, encoding="utf-8")
        self.assertEqual(pc.load(self.srt)["items"], [])                   # 改好的不再問

    def test_same_word_in_neighbouring_lines(self):
        cues = [{"start": i * 1.0, "end": i + .9, "text": x} for i, x in enumerate(("四重和四重", "四重", "好"))]
        d = pc.build(cues, [(t, "疑似遊戲名詞", "四重 → 侍從？") for t in (.2, .7, .9)], [])
        self.assertEqual([it["options"][1]["text"] for it in d["items"]], ["侍從和侍從", "侍從"])

    def test_join_and_split(self):
        raw = self.srt.read_bytes()
        d = pc.apply(self.srt, [{"id": 2, "text": "埋藏之刃", "prev": True}])
        c = ps.parse_srt(self.srt)
        self.assertEqual(self.texts(), [LINES[0], LINES[1] + "埋藏之刃", LINES[3], LINES[4]])
        self.assertEqual((c[1]["start"], c[1]["end"]), (2.123, 5.5))       # 時間從上一句開頭到這句結尾
        self.assertTrue(d["items"][1]["prev"])
        pc.apply(self.srt, [{"id": 2, "text": "埋藏之刃很痛"}])              # 接好之後還能改自己那一段
        self.assertEqual(self.texts()[1], LINES[1] + "埋藏之刃很痛")
        pc.apply(self.srt, [{"id": 2, "text": LINES[2], "prev": False}])
        self.assertEqual(self.srt.read_bytes(), raw)                       # 拆開完全還原

    def test_join_next_keeps_the_other_item_working(self):
        raw = self.srt.read_bytes()
        pc.apply(self.srt, [{"id": 2, "text": LINES[2], "next": True}])
        self.assertEqual(self.texts(), LINES[:2] + [LINES[2] + LINES[3], LINES[4]])
        d = pc.apply(self.srt, [{"id": 3, "text": "感謝大家"}])             # 被接的那句也是一題，只改到自己那一段
        self.assertEqual(self.texts()[2], LINES[2] + "感謝大家")
        self.assertTrue(d["items"][2]["prev"])
        pc.apply(self.srt, [{"id": 2, "text": ""}])                        # 刪掉前半，後半不會跑去接更前面
        self.assertEqual(self.texts(), LINES[:2] + ["感謝大家", LINES[4]])
        pc.apply(self.srt, [{"id": 2, "text": LINES[2]}, {"id": 3, "text": LINES[3]}])
        self.assertEqual(self.srt.read_bytes(), raw)

    def test_join_both_sides(self):
        pc.apply(self.srt, [{"id": 2, "text": "A 1", "prev": True}, {"id": 2, "text": "A 1", "next": True}])
        self.assertEqual(self.texts(), [LINES[0], LINES[1] + "A 1" + LINES[3], LINES[4]])
        self.assertEqual(pc._glue("PoE", "2"), "PoE 2")

    def test_edit_neighbour_line(self):
        d = pc.apply(self.srt, [{"at": 8.123, "text": "不是題目也能改"}, {"at": 6.123, "text": "剛好是題目"}])
        self.assertEqual(self.texts()[3:], ["剛好是題目", "不是題目也能改"])
        self.assertTrue(d["items"][2]["done"])
        with self.assertRaises(ValueError):
            pc.apply(self.srt, [{"at": 99, "text": "x"}])

    def test_command_line(self):
        def run(cmd, inp=""):
            r = subprocess.run([sys.executable, str(ROOT / "poe_confirm.py"), cmd, str(self.srt)],
                               input=inp.encode(), capture_output=True, check=True)
            return json.loads(r.stdout.decode("utf-8"))
        self.assertEqual(len(run("list")["items"]), 3)
        self.assertEqual(run("apply", json.dumps([{"id": 1, "text": "今天玩侍從"}]))["changed"], 1)

    def test_window_needs_key_and_saves(self):
        import poe_confirm_web as web
        s, url = web.make_server(self.srt)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with self.assertRaises(urllib.error.HTTPError):
            opener.open(url.split("?")[0] + "data")
        body = json.dumps([{"id": 1, "text": "今天玩侍從"}]).encode()
        d = json.loads(opener.open(url.replace("/?", "/pick?"), body).read())
        self.assertEqual((d["changed"], d["items"][0]["after"]), (1, LINES[1]))
        self.assertEqual(self.texts()[0], "今天玩侍從")


if __name__ == "__main__":
    unittest.main()
