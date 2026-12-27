# -*- coding: utf-8 -*-
"""
SRT → YouTube 章節時間軸（流亡黯道字幕工坊）
用法：python poe_chapters.py 字幕.srt [--out-dir 資料夾] [--provider deepseek|gemini|openai|claude] [--vocab 詞彙庫.csv]

- AI 看完整份字幕，挑出換主題的那一句並取標題；時間由程式從那一句字幕查出來，AI 不會自己編時間。
- 照 YouTube 的規定：第一個 0:00、至少 3 段、每段至少 10 秒；太近的會合併。標題 10 字以內。
- 輸出：「… 時間軸.txt」，直接貼到影片說明欄。
- 金鑰跟翻譯、AI 校對共用（subtitle_ai_config.json）。
"""
import argparse
import json
import re
import sys
import time
import urllib.error
from pathlib import Path

import poe_translate as T

say = T.say
MIN_CHAPTERS = 3        # YouTube：少於 3 段不會顯示章節
MIN_GAP = 10            # YouTube：每段至少 10 秒
LONG_GAP = 30           # 5 分鐘以上的影片：不到 30 秒的段落太碎，也合併
MAX_CHAPTERS = 20
TITLE_MAX = 10          # 標題字數（兩個英數字算一個字）
PART = 2500             # 很長的直播分段送，每段的字幕句數
LATE_START = 45         # 第一句晚於這個秒數，提醒前面可能漏了

SYSTEM = """你是台灣流亡黯道（Path of Exile）YouTuber「惡魔貓」的剪輯助理，要替影片做 YouTube 章節時間軸。
你會拿到整份字幕，每行是「編號<TAB>時間<TAB>字幕」。

規則：
1. 只回傳 JSON：{"chapters":[{"id":<編號>,"title":"<標題>"}]}，照時間順序。
2. id 是「開始講新主題的那一句」的編號，必須是字幕裡有的編號。選真正開始講的那一句，不要選前一個主題的收尾。
3. 只在主題真的換了才切，不要平均切，也不要把同一個主題切碎。閒聊、離題一下又回來不用切。
4. 標題用繁體中文（台灣用語），10 個字以內，具體寫出這段在講什麼，讓觀眾一看就知道要不要點，
   例如「碑牌選哪些詞綴」「無盡深淵打法」。不要寫「介紹」「說明一下」「接下來」這種空話，不要標點、表情符號、編號或時間。
5. 每個標題都要不一樣。字幕沒講到的內容不要寫。
6. 字幕是語音辨識來的，可能有錯字。遊戲名詞請用「本片名詞」裡的正確寫法；英文術語（Build、Boss、DPS）保持原樣。
7. 一律寫「或是」，不要寫「或者」「或著」。"""


# ───────────── 小工具 ─────────────
def _sec(stamp):
    h, m, s = stamp.strip().replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def cue_times(cues):
    """每句字幕的 (開始, 結束) 秒數。"""
    out = []
    for c in cues:
        a, b = c["time"].split("-->")
        out.append((_sec(a), _sec(b)))
    return out


def fmt(sec):
    sec = int(sec)
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def title_len(t):
    """中文一個字算 1，英數字兩個算 1，空格不算。"""
    t = t.replace(" ", "")
    half = sum(1 for ch in t if ord(ch) < 128)
    return len(t) - half + (half + 1) // 2


def clean_title(t):
    t = re.sub(r"\s+", " ", str(t or "")).strip()
    t = re.sub(r"^(?:\d+:)?\d{1,2}:\d{2}\s*", "", t)            # AI 多寫的時間
    t = re.sub(r"^\d+[.、)]\s*(?=\D)", "", t)                    # 多寫的編號（「0.5更新」不會被切）
    t = t.replace("或者", "或是").replace("或著", "或是")
    return t.strip(" 。，、,.!！:：-—\"「」")


def first_number(path):
    """SRT 第一句的編號；沒有編號（SBV／VTT）回傳 None。"""
    lines = T.normalize_subs(T._decode(Path(path).read_bytes())).split("\n")
    for i, ln in enumerate(lines):
        if "-->" in ln:
            prev = lines[i - 1].strip() if i else ""
            return int(prev) if prev.isdigit() else None
    return None


def min_gap(end):
    return LONG_GAP if end >= 300 else MIN_GAP


# ───────────── AI ─────────────
def target(minutes):
    """這個長度建議切幾段（下限, 上限）。"""
    hi = min(MAX_CHAPTERS, max(5, round(minutes / 2)))
    return max(MIN_CHAPTERS, min(10, round(minutes / 4))), hi


def build_prompt(cues, times, names, title, count, gap, problem=""):
    items = "\n".join(f"{c['id']}\t{fmt(t[0])}\t{c['zh']}" for c, t in zip(cues, times))
    p = (f"影片名稱：{title}\n本片名詞：{'、'.join(names) or '（無）'}\n"
         f"大約切 {count[0]} 到 {count[1]} 段，以主題為準；每段至少 {gap} 秒，太短的跟前後合成一段，標題寫佔時間最多的主題。\n\n字幕：\n{items}")
    return p + (f"\n\n上一次的回答有問題，請修正後重新回傳完整的 JSON：\n{problem}" if problem else "")


def parse_reply(txt):
    m = re.search(r"\{.*\}", txt, re.S)
    d = json.loads(m.group(0) if m else txt)
    out = []
    for r in d["chapters"]:
        try:
            out.append((int(r["id"]), clean_title(r.get("title"))))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def ask(call, prompt, wait=time.sleep):
    """問 AI 一次；忙碌、斷線、格式不對會重試，金鑰或餘額問題直接停。"""
    err = ""
    for attempt in range(4):
        if attempt:
            wait(5 * attempt)
        try:
            return parse_reply(call(prompt))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise RuntimeError(f"金鑰無效或沒有權限（HTTP {e.code}）。請在工具裡重新設定 AI 金鑰。")
            if e.code == 402:
                raise RuntimeError("AI 帳戶餘額不足（HTTP 402），請先儲值。")
            err = f"AI 伺服器忙碌（HTTP {e.code}）"
        except (urllib.error.URLError, OSError) as e:
            err = f"連不上 AI 伺服器（{e}）"
        except (ValueError, KeyError, IndexError, TypeError):
            err = "AI 回覆格式不對"
        say(f"提醒：{err}，重試…")
    raise RuntimeError(f"{err}，試了 4 次都沒成功，請稍後再試。")


# ───────────── 整理章節 ─────────────
def tidy(rows, starts, end):
    """rows=[(字幕編號, 標題)] → [(秒數, 標題)]：時間查字幕、第一段改成 0:00、太短的合併。"""
    gap = min_gap(end)
    marks = {}
    for i, title in sorted(rows, key=lambda r: r[0]):
        if i in starts and title:
            marks.setdefault(int(starts[i]), title)
    marks = sorted(marks.items())
    if not marks:
        return []
    marks[0] = (0, marks[0][1])
    out = []
    for k, (t, title) in enumerate(marks):
        if out and t - out[-1][0] < gap:
            nxt = marks[k + 1][0] if k + 1 < len(marks) else end
            if nxt - t > t - out[-1][0]:                 # 留下講得比較久的那個標題
                out[-1] = (out[-1][0], title)
        elif out and out[-1][1] == title:
            continue                                     # 連續同名就是同一段
        else:
            out.append((t, title))
    if len(out) > 1 and end - out[-1][0] < gap:      # 最後一段太短，併進前一段
        out.pop()
    return out


def problems(chapters, gap=MIN_GAP):
    out = []
    if len(chapters) < MIN_CHAPTERS:
        out.append(f"- 有效的段落只有 {len(chapters)} 段，至少要 {MIN_CHAPTERS} 段，每段至少 {gap} 秒")
    out += [f"- 標題「{t}」超過 {TITLE_MAX} 個字，請縮短" for _, t in chapters if title_len(t) > TITLE_MAX]
    return out


def make_chapters(cues, names, title, call, progress=say, wait=time.sleep):
    times = cue_times(cues)
    starts = {c["id"]: t[0] for c, t in zip(cues, times)}
    end = max(t[1] for t in times)
    parts = [(cues[i:i + PART], times[i:i + PART]) for i in range(0, len(cues), PART)]
    if len(parts) > 1 and len(parts[-1][0]) < PART // 4:           # 最後剩一小段就併進前一份
        tail = parts.pop()
        parts[-1] = (parts[-1][0] + tail[0], parts[-1][1] + tail[1])
    full, gap = target(end / 60), min_gap(end)
    rows = []
    for n, (cs, ts) in enumerate(parts):
        progress(f"時間軸進度 {n}/{len(parts)}")
        if len(parts) == 1:
            count = full
        else:
            count = (2, max(2, MAX_CHAPTERS // len(parts)))
        got = ask(call, build_prompt(cs, ts, names, title, count, gap), wait)
        bad = problems(tidy(got, starts, end), gap) if len(parts) == 1 else \
            [b for b in problems([(0, t) for _, t in got]) if "標題" in b]
        if bad:                                                    # 只重問一次，還是不行就留著並提醒
            again = ask(call, build_prompt(cs, ts, names, title, count, gap, "\n".join(bad)), wait)
            new = tidy(again, starts, end) if len(parts) == 1 else again
            if len(new) >= min(MIN_CHAPTERS, len(got)):
                got = again
        rows += got
    progress(f"時間軸進度 {len(parts)}/{len(parts)}")
    return tidy(rows, starts, end)


def to_text(chapters):
    return "\n".join(f"{fmt(t)} {title}" for t, title in chapters)


def main():
    ap = argparse.ArgumentParser(description="SRT → YouTube 章節時間軸")
    ap.add_argument("srt")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--provider", default="", choices=["", *T.PROVIDERS])
    ap.add_argument("--vocab", default=str(T.BASE / T.VOCAB_NAME))
    args = ap.parse_args()

    src = Path(args.srt)
    if not src.exists():
        say(f"找不到檔案：{src}")
        return 2
    cues = [c for c in T.read_srt(src) if c["zh"]]
    if not cues:
        say("錯誤：這個檔案裡沒有讀到任何字幕。")
        return 2
    times = cue_times(cues)
    if max(t[1] for t in times) < MIN_CHAPTERS * MIN_GAP:
        say(f"錯誤：影片不到 {MIN_CHAPTERS * MIN_GAP} 秒，YouTube 不支援章節。")
        return 2
    provider, key, model = T.pick_provider(args.provider or None)
    if not key:
        say(f"缺少 AI 金鑰：請在工具裡按「AI 金鑰」貼上 {T.PROVIDERS[provider]['name']} 的 API Key。")
        return 3

    say(f"讀取字幕：{len(cues)} 句　·　使用 {T.PROVIDERS[provider]['name']}（{model}）")
    warns = []
    num = first_number(src)
    if num is not None and num > 1:
        warns.append(f"第一句字幕的編號是 {num}，不是 1，前面可能漏了 {num - 1} 句，請確認匯出的檔案是否完整。")
    elif times[0][0] > LATE_START:
        warns.append(f"第一句字幕到 {fmt(times[0][0])} 才出現，前面可能漏了，請確認。")
    names = [zh for zh, _ in T.load_glossary(args.vocab, "".join(c["zh"] for c in cues), limit=120)]
    stem, out = T.out_folder(src, args.out_dir)

    t0 = time.time()
    try:
        chapters = make_chapters(cues, names, stem, lambda p: T.call_ai(provider, key, model, p, SYSTEM))
    except RuntimeError as e:
        say(f"錯誤：{e}")
        return 4
    if not chapters:
        say("錯誤：AI 沒有回傳可以用的段落，請再按一次。")
        return 4
    if len(chapters) < MIN_CHAPTERS:
        warns.append(f"只有 {len(chapters)} 段，YouTube 要 {MIN_CHAPTERS} 段以上才會顯示章節。")
    for t, title in chapters:
        if title_len(title) > TITLE_MAX:
            warns.append(f"{fmt(t)} 的標題超過 {TITLE_MAX} 個字：{title}")

    text = to_text(chapters)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{stem} 時間軸.txt"
    path.write_text(text + "\n", encoding="utf-8-sig")
    say("\n" + text + "\n")
    for w in warns:
        say(f"提醒：{w}")
    say(f"完成：時間軸 {len(chapters)} 段，提醒 {len(warns)} 項，花了 {int(time.time() - t0)} 秒。")
    say(f"時間軸位置：{path}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    sys.exit(main())
