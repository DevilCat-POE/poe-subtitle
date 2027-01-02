# -*- coding: utf-8 -*-
"""
驗證 AI 校對流程、本片名詞與日文幻聽（樣本自製，AI 用假的回答，不需要金鑰）：
  python 開發工具/test_proof.py
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import poe_claude  # noqa: E402
import poe_phonetic  # noqa: E402
import poe_proof  # noqa: E402
import poe_subtitle as ps  # noqa: E402

HEAD = "遊戲,類型,分類,繁體中文,簡體中文,英文,誤聽寫法,自動替換,來源,備註\n"


def cues(*texts, conf=1.0):
    return [{"start": i * 2.0, "end": i * 2.0 + 1.9, "text": t, "conf": conf} for i, t in enumerate(texts)]


def reply(*fix):
    return json.dumps({"fix": [dict(zip(("id", "zh", "why", "sure"), f)) for f in fix]}, ensure_ascii=False)


class ProofTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.vocab = Path(t.name) / "詞庫.csv"
        self.write("流亡黯道2,人工詞彙,系統,埋藏之刃,,,,,測試,", "流亡黯道2,人工詞彙,系統,侍從,,,,,測試,")

    def write(self, *rows):
        self.vocab.write_text(HEAD + "\n".join(rows) + "\n", encoding="utf-8")

    def proof(self, cs, *answers, **kw):
        prompts, left = [], list(answers)

        def fn(prompt):
            prompts.append(prompt)
            a = left.pop(0) if left else reply()
            if isinstance(a, Exception):
                raise a
            return a
        return poe_proof.proofread(cs, self.vocab, progress=lambda *_: None, call_fn=fn, **kw), prompts

    def test_context_reaches_prompt(self):
        cs = cues("今天花了3低", "召喚四重來玩", conf=.1)
        _, prompts = self.proof(cs, title="1221 是從", topics=["侍從"], hints={0: [("低", "D")]}, low_conf=.15, passes=1)
        for want in ("影片名稱：1221 是從", "低→D", "四重→侍從", "〔辨識沒把握〕"):
            self.assertIn(want, prompts[0])

    def test_past_fixes_reach_prompt(self):
        cs = cues("仙奴戰王太強了", "今天天氣很好")
        _, prompts = self.proof(cs, past=[("仙奴戰王", "先祖戰吼")], passes=1)
        self.assertIn("〔他以前改過：仙奴戰王→先祖戰吼〕", prompts[0])

    def test_doubts(self):
        cs = cues("你把這個東西 消卸成", "今天天氣很好", "我也是")
        ans = json.dumps({"ask": [{"id": 1, "options": ["你把這個東西 削切成"], "why": "不成詞"}, {"id": 3, "options": []}, {"id": 99}]})
        got = poe_proof.find_doubts(cs, self.vocab, call_fn=lambda _: ans)
        self.assertEqual(got, ([(0, ["你把這個東西 削切成"], "不成詞"), (2, [], "")], True))
        self.assertEqual(cs[0]["text"], "你把這個東西 消卸成")            # 只問，不改字幕

    def test_doubts_survive_bad_answers(self):
        def broken(_):
            raise urllib.error.URLError("沒網路")
        self.assertEqual(poe_proof.find_doubts(cues("今天"), self.vocab, call_fn=broken), ([], False))
        self.assertEqual(poe_proof.find_doubts(cues("今天"), self.vocab, call_fn=lambda _: "不是 JSON"), ([], False))

    def test_second_pass_knows_first_fixes(self):
        cs = cues("我想吃蘋果排", "蘋果牌很好吃")
        (applied, _, ok), prompts = self.proof(cs, reply((1, "我想吃蘋果派", "", True)), reply((2, "蘋果派很好吃", "", True)))
        self.assertEqual([c["text"] for c in cs], ["我想吃蘋果派", "蘋果派很好吃"])
        self.assertIn("果排→果派", prompts[1])
        self.assertTrue(ok)
        self.assertEqual(len(applied), 2)

    def test_unsure_same_sound_term_is_applied(self):
        cs = cues("可以埋出埋藏職任", "我覺得很好看")
        (applied, suggested, _), _ = self.proof(cs, reply((1, "可以埋出埋藏之刃", "", False), (2, "我覺得很好玩", "", False)), passes=1)
        self.assertEqual([c["text"] for c in cs], ["可以埋出埋藏之刃", "我覺得很好看"])
        self.assertEqual((len(applied), len(suggested)), (1, 1))

    def test_marks_never_leak_into_subtitles(self):
        cs = cues("今天花了3低")
        self.proof(cs, reply((1, "今天花了3D〔可能聽錯：低→D〕", "", True)), passes=1)
        self.assertEqual(cs[0]["text"], "今天花了3D")

    def test_added_or_removed_words_are_only_suggested(self):
        cs = cues("不想花深淵迴響", "去狩獵場打王")
        (applied, suggested, _), _ = self.proof(cs, reply((1, "不想花深淵迴響之兆", "", True), (2, "去獵場打王", "", True)), passes=1)
        self.assertEqual([c["text"] for c in cs], ["不想花深淵迴響", "去狩獵場打王"])
        self.assertEqual((applied, len(suggested)), ([], 2))

    def test_common_words_do_not_spread(self):
        cs = cues("這個真的真詞", "真的真的不知道", "再打毒蛇飼咬", "按毒蛇飼咬")
        self.proof(cs, reply((1, "這個石真詞", "", True), (3, "再打毒蛇噬咬", "", True)), passes=1)
        self.assertEqual([c["text"] for c in cs][1:], ["真的真的不知道", "再打毒蛇噬咬", "按毒蛇噬咬"])

    def test_failure_is_reported_as_incomplete(self):
        err = urllib.error.HTTPError("", 402, "", None, None)
        (applied, _, ok), _ = self.proof(cues("一二三"), err)
        self.assertEqual((applied, ok), ([], False))
        (_, _, ok), _ = self.proof(cues("一二三"), "不是 JSON", "不是 JSON", "不是 JSON", passes=1)
        self.assertFalse(ok)


class PipelineTest(unittest.TestCase):
    def test_keywords_never_reach_whisper(self):
        seen = {}

        def fake(src, args, prompt):
            seen.update(vars(args), prompt=prompt)
            return [{"w": c, "s": i * .3, "e": i * .3 + .3, "p": 1.0} for i, c in enumerate("我用球燈杵打王")], "", []
        keep = ps.transcribe, ps.poe_archive.archive
        ps.transcribe, ps.poe_archive.archive = fake, lambda *a, **k: None
        self.addCleanup(lambda: (setattr(ps, "transcribe", keep[0]), setattr(ps.poe_archive, "archive", keep[1])))
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "詞庫.csv").write_text(HEAD, encoding="utf-8")
            (t / "片.mp4").write_bytes(b"")
            with contextlib.redirect_stdout(io.StringIO()):
                ps.main([str(t / "片.mp4"), "--vocab", str(t / "詞庫.csv"), "--out-dir", str(t), "--flat", "--keywords=囚神杵"])
            srt = (t / "片 字幕.srt").read_text(encoding="utf-8")
        self.assertNotIn("囚神杵", seen["prompt"])
        self.assertNotIn("hotwords", seen)
        self.assertIn("囚神杵", srt)                       # 辨識完後照樣換回關鍵字

    def test_learns_when_reusing_heard_words(self):
        """沿用聽過的字（丟原文.json）也要先自動學習；--no-learn 才不學。"""
        import poe_learn
        calls = []
        keep = poe_learn.update, ps.poe_archive.archive
        poe_learn.update = lambda *a, **k: calls.append(k["skip_name"]) or {"auto": 0, "pairs": [], "videos": 0}
        ps.poe_archive.archive = lambda *a, **k: None
        self.addCleanup(lambda: (setattr(poe_learn, "update", keep[0]), setattr(ps.poe_archive, "archive", keep[1])))
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "詞庫.csv").write_text(HEAD, encoding="utf-8")
            words = [{"w": c, "s": i * .3, "e": i * .3 + .3, "p": 1.0} for i, c in enumerate("今天天氣很好")]
            (t / "片 原文.json").write_text(json.dumps(words), encoding="utf-8")
            for extra in ([], ["--no-learn"]):
                with contextlib.redirect_stdout(io.StringIO()):
                    ps.main([str(t / "片 原文.json"), "--vocab", str(t / "詞庫.csv"), "--out-dir", str(t), "--flat", *extra])
        self.assertEqual(calls, ["片"])

    def test_drop_kana(self):
        keep, notes = ps.drop_kana(cues("ご視聴ありがとうございました", "我の最愛", "一般字幕"))
        self.assertEqual([c["text"] for c in keep], ["我の最愛", "一般字幕"])
        self.assertEqual(len(notes), 1)

    def test_hints_find_their_cue(self):
        cs = cues("花了3低", "很便宜")
        flags = [(0.5, "待確認詞", "「低」可能是「D」（單字）"), (2.5, "低信心", "第 2 句"), (2.5, "疑似遊戲名詞", "便宜 → 辯疑？")]
        self.assertEqual(ps.hints_by_cue(flags, cs), {0: [("低", "D")], 1: [("便宜", "辯疑")]})

    def test_judged_hints_move_to_the_end(self):
        flags = [(0.5, "待確認詞", "「低」可能是「D」")]
        with tempfile.TemporaryDirectory() as t:
            for ok in (True, False):
                p = Path(t) / "r.txt"
                ps.write_review(p, [], flags, [], "片", ([], [], ok))
                s = p.read_text(encoding="utf-8-sig")
                self.assertEqual("聽原音確認（0 項）" in s and "## 五" in s, ok)

    def test_chained_rules(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "詞庫.csv"
            row = "流亡黯道2,誤聽修正,名稱,{1},,,{0},是,測試,\n"
            p.write_text(HEAD + row.format("毒舌", "毒蛇") + row.format("毒蛇飼咬", "毒蛇噬咬"), encoding="utf-8")
            units = ps.words_to_units([{"w": c, "s": i, "e": i + 1} for i, c in enumerate("再按毒舌飼咬吧")])
            self.assertEqual("".join(u[0] for u in ps.apply_auto(units, ps.Vocab(p), [])), "再按毒蛇噬咬吧")

    @unittest.skipUnless(poe_phonetic.AVAILABLE and poe_phonetic.jieba, "需要 pypinyin、jieba")
    def test_auto_topics_fix_same_sound(self):
        text = "先祖戰吼很強，先祖戰吼好用，我愛先祖戰吼，按下仙屬戰吼"
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "詞庫.csv"
            p.write_text(HEAD + "流亡黯道2,人工詞彙,系統,先祖戰吼,,,,,測試,\n", encoding="utf-8")
            v = ps.Vocab(p)
            units = ps.words_to_units([{"w": c, "s": i, "e": i + 1} for i, c in enumerate(text)])
            topics = ps.auto_topics(units, v, poe_phonetic.PhoneticIndex(v.known_terms()))
            self.assertEqual(topics, ["先祖戰吼"])
            m = poe_phonetic.KeywordMatcher(topics, near_min=4)
            self.assertTrue("".join(u[0] for u in ps.apply_keywords(units, m, [], [])).endswith("按下先祖戰吼"))


class ClaudeTest(unittest.TestCase):
    setUp, write = ProofTest.setUp, ProofTest.write

    def review(self, cs, answer, **kw):
        prompts = []

        def fn(prompt):
            prompts.append(prompt)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return poe_claude.review(cs, self.vocab, progress=lambda *_: None, ask_fn=fn, **kw), prompts

    def test_review(self):
        cs = cues("召喚四重來玩", "今天花了3低", "天氣很好", "賣糖職任", "不用改")
        got, prompts = self.review(cs, "好的：" + json.dumps({"fix": [
            {"id": 1, "zh": "召喚侍從來玩", "sure": True}, {"id": 2, "zh": "今天花了3D", "sure": False},
            {"id": 3, "zh": "完全不一樣的另外一句", "sure": True}, {"id": 99, "zh": "沒有這句", "sure": True}],
            "doubt": [{"id": 4, "options": ["埋藏之刃"], "why": "不成詞"}]}, ensure_ascii=False),
            title="測試片", past=[("賣糖", "埋藏")])
        applied, suggested, doubts = got
        self.assertEqual([c["text"] for c in cs], ["召喚侍從來玩", "今天花了3低", "天氣很好", "賣糖職任", "不用改"])
        self.assertEqual(len(applied), 1)
        self.assertEqual({x[2] for x in suggested}, {"今天花了3D", "完全不一樣的另外一句"})      # 差太多的改成問
        self.assertEqual(doubts, [(3, ["埋藏之刃"], "不成詞")])
        for want in ("測試片", "四重→侍從", "〔他以前改過：賣糖→埋藏〕"):
            self.assertIn(want, prompts[0])

    def test_failure_keeps_cues(self):
        for bad in (RuntimeError("額度用完"), "看不懂", '{"fix":[{"id":"x"}]}', "[]"):
            cs = cues("召喚四重來玩")
            self.assertIsNone(self.review(cs, bad)[0])
            self.assertEqual(cs[0]["text"], "召喚四重來玩")

    def test_falls_back(self):
        """Claude 失敗時要照樣跑原本的 AI 校對。"""
        keep = poe_claude.review, poe_proof.proofread, poe_proof.find_doubts
        called = []
        poe_claude.review = lambda *a, **k: None
        poe_proof.proofread = lambda *a, **k: called.append("proof") or ([], [], True)
        poe_proof.find_doubts = lambda *a, **k: called.append("doubt") or ([], True)
        try:
            with tempfile.TemporaryDirectory() as t, contextlib.redirect_stdout(io.StringIO()):
                p = Path(t) / "片.srt"
                p.write_text("1\n00:00:01,000 --> 00:00:02,000\n召喚四重\n", encoding="utf-8")
                ps.main([str(p), "--vocab", str(self.vocab), "--out-dir", t, "--flat", "--no-pack", "--ai-claude"])
        finally:
            poe_claude.review, poe_proof.proofread, poe_proof.find_doubts = keep
        self.assertEqual(called, ["proof", "doubt"])

    def test_api_key_not_passed(self):
        import os
        import subprocess
        from unittest import mock
        seen = {}

        def run(cmd, **kw):
            seen.update(kw, cmd=cmd)
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"is_error": True, "result": "limit"}).encode(), b"")
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), mock.patch("poe_claude.find_exe", lambda: "claude"), \
                mock.patch("subprocess.run", run), self.assertRaises(RuntimeError):
            poe_claude.ask("字幕")
        self.assertNotIn("ANTHROPIC_API_KEY", seen["env"])
        self.assertEqual(seen["cmd"][seen["cmd"].index("--tools") + 1], "")


class VocabPathTest(unittest.TestCase):
    """fix_vocab_path 在圖形介面檔裡，那個檔需要 tkinter；這裡只取出函式來測。"""

    def setUp(self):
        import ast
        src = (Path(ps.__file__).with_name("poe_subtitle_gui.py")).read_text(encoding="utf-8")
        fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "fix_vocab_path")
        env = {"Path": Path, "BASE": Path("."), "VOCAB_NAME": "火炬和流亡詞彙庫.csv"}
        exec(compile(ast.Module([fn], []), "gui", "exec"), env)      # noqa: S102
        self.fix = env["fix_vocab_path"]
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.new, self.old = Path(t.name) / "新", Path(t.name) / "舊"
        for d in (self.new, self.old):
            d.mkdir()
            (d / "火炬和流亡詞彙庫.csv").write_text("x", encoding="utf-8")
        (self.old / "我的詞庫.csv").write_text("x", encoding="utf-8")

    def run_fix(self, path):
        cfg = {"vocab": str(path) if path else ""}
        return self.fix(cfg, self.new), Path(cfg["vocab"])

    def test_paths(self):
        own, stale, mine = self.new / "火炬和流亡詞彙庫.csv", self.old / "火炬和流亡詞彙庫.csv", self.old / "我的詞庫.csv"
        self.assertEqual(self.run_fix(stale), (str(stale), own))            # 舊資料夾的內建詞庫 → 換掉
        self.assertEqual(self.run_fix(own), ("", own))
        self.assertEqual(self.run_fix(""), ("", own))
        self.assertEqual(self.run_fix(self.old / "不見了.csv"), ("", own))
        self.assertEqual(self.run_fix(mine), ("", mine))                    # 自己選的其他檔名 → 保留


if __name__ == "__main__":
    unittest.main()
