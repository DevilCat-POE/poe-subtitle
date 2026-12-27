# -*- coding: utf-8 -*-
"""
SRT 中文 → 英文翻譯（流亡黯道字幕工坊）
用法：python poe_translate.py 字幕.srt [--out-dir 資料夾] [--provider deepseek|gemini|openai] [--vocab 詞彙庫.csv]

- 時間軸完全照原本的 SRT，一句中文字幕對一句英文字幕（剪映／PR 直接替換）。
- 一句話被切成好幾行字幕時，AI 會先理解整句，再把英文按順序分到那幾行。
- 遊戲術語用詞庫裡的官方英文名稱（例：昇華 → Ascendancy）。
- 輸出：「… 英文.srt」「… 中英雙語.srt」「… 英文.review.txt」（AI 沒把握、懷疑原字幕有錯字的地方）。
- 金鑰放在 subtitle_ai_config.json（只存在你的電腦，自動更新不會覆蓋、也不會上傳）。
"""
import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "subtitle_ai_config.json"
VOCAB_NAME = "火炬和流亡詞彙庫.csv"

PROVIDERS = {
    "deepseek": {"name": "DeepSeek", "model": "deepseek-chat", "url": "https://api.deepseek.com/chat/completions"},
    "gemini": {"name": "Google Gemini", "model": "gemini-2.5-flash",
               "url": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"},
    "openai": {"name": "OpenAI", "model": "gpt-4.1-mini", "url": "https://api.openai.com/v1/chat/completions"},
    "claude": {"name": "Claude（Anthropic）", "model": "claude-sonnet-5-5", "url": "https://api.anthropic.com/v1/messages"},
}

# 不在詞庫英文欄、但一定要固定的譯名
FIXED = [("惡魔貓", "DevilCat"), ("流亡黯道2", "Path of Exile 2"), ("流亡黯道", "Path of Exile"),
         ("昇華", "Ascendancy"), ("天賦樹", "passive tree"), ("精魂", "Spirit"), ("能量護盾", "Energy Shield"),
         ("開荒", "league start"), ("開季", "league start"), ("流派", "build")]

BATCH = 40          # 每次送給 AI 的字幕句數
CONTEXT = 6         # 前文參考句數
WORKERS = 3         # 同時送出的批次


def say(*a):
    print(*a, flush=True)


# ───────────── SRT ─────────────
_SBV_RE = re.compile(r"^\s*(\d+:\d{1,2}:\d{1,2}[.,]\d{1,3})\s*,\s*(\d+:\d{1,2}:\d{1,2}[.,]\d{1,3})\s*$")


def _ts(x):
    """各種時間寫法 → SRT 的 HH:MM:SS,mmm（支援 0:00:01.500、00:01.500、00:00:01,500）。"""
    x = x.strip().replace(",", ".")
    parts = x.split(":")
    if len(parts) == 2:
        parts = ["0"] + parts
    h, m, s = parts[-3], parts[-2], parts[-1]
    sec, _, ms = s.partition(".")
    return f"{int(h):02d}:{int(m):02d}:{int(sec):02d},{(ms + '000')[:3]}"


def normalize_subs(s):
    """SRT／YouTube SBV／WebVTT 都轉成 SRT 文字。SBV 是 YouTube Studio 下載的字幕，
    時間寫成「0:00:00.100,0:00:01.880」，沒有序號和 -->。"""
    s = s.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for ln in s.split("\n"):
        m = _SBV_RE.match(ln)
        if m:
            out.append(f"{_ts(m.group(1))} --> {_ts(m.group(2))}")
        elif "-->" in ln:
            a, b = ln.split("-->", 1)
            b = b.strip().split()[0] if b.strip() else b          # 去掉 VTT 的位置設定
            try:
                out.append(f"{_ts(a)} --> {_ts(b)}")
            except Exception:
                out.append(ln)
        else:
            out.append(ln)
    return "\n".join(out)


def _decode(raw):
    for enc in ("utf-8-sig", "utf-16", "cp950", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_srt(path):
    s = normalize_subs(_decode(Path(path).read_bytes()))
    cues = []
    for blk in re.split(r"\n\s*\n", s.strip()):
        lines = [x for x in blk.split("\n")]
        k = next((i for i, x in enumerate(lines) if "-->" in x), None)
        if k is None:
            continue
        text = " ".join(x.strip() for x in lines[k + 1:] if x.strip())
        cues.append({"id": len(cues) + 1, "time": lines[k].strip(), "zh": text})
    return cues


def wrap_en(t, width=48):
    """英文太長時拆成兩行（從最靠近中間的空格斷開）。"""
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= width or " " not in t:
        return t
    mid = len(t) // 2
    cut = min((i for i, ch in enumerate(t) if ch == " "), key=lambda i: abs(i - mid))
    return t[:cut] + "\n" + t[cut + 1:]


def write_srt(path, cues, field):
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        for n, c in enumerate(cues, 1):
            f.write(f"{n}\n{c['time']}\n{field(c)}\n\n")


# ───────────── 詞庫 → 術語對照 ─────────────
def load_glossary(vocab, text, limit=260):
    paths = []
    if vocab and Path(vocab).exists():
        paths.append(Path(vocab))
        paths += sorted(Path(vocab).parent.glob("*術語補充*.csv"), key=lambda q: (q.name.startswith("個人"), q.name))
    pairs, rank = {}, {}
    for p in paths:
        try:
            with open(p, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    zh, en = (r.get("繁體中文") or "").strip(), (r.get("英文") or "").strip()
                    if len(zh) < 2 or not en or not re.search(r"[A-Za-z]", en) or zh not in text:
                        continue
                    game, typ, cat = r.get("遊戲", ""), r.get("類型", ""), r.get("分類", "")
                    if "火炬" in game:
                        continue
                    if typ == "官方詞條":
                        if any(x in cat for x in ("Atlas", "Bloodline", "Divination", "Map")):
                            continue                     # 一代地圖、卡片名稱：跟日常用詞撞名
                        if len(zh) <= 2 and "class" not in cat.lower():
                            continue                     # 兩個字的官方詞太容易誤套（削弱≠Enervation）
                        if len(zh) <= 2 and en.startswith("The "):
                            continue
                        score = 2 if "2" in game else 1
                    elif typ == "人工詞彙":
                        score = 3                        # 你自己整理的用語最優先
                    else:
                        score = 0
                    if score >= rank.get(zh, -1):
                        pairs[zh], rank[zh] = en, score
        except Exception:
            continue
    for zh, en in FIXED:
        if zh in text:
            pairs[zh] = en                               # 固定譯名蓋過一切
    # 長的詞優先（「暗影刺客」比「刺客」重要），並排除被更長詞完全包含的短詞
    keys = sorted(pairs, key=len, reverse=True)
    out = []
    for k in keys:
        if any(k in o and k != o and text.count(k) == text.count(o) for o, _ in out):
            continue
        out.append((k, pairs[k]))
        if len(out) >= limit:
            break
    return out


# ───────────── AI 呼叫 ─────────────
def load_config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def pick_provider(want=None):
    cfg = load_config()
    keys = cfg.get("keys") if isinstance(cfg.get("keys"), dict) else {}
    env = {p: os.environ.get(p.upper() + "_API_KEY", "") for p in PROVIDERS}
    order = [want] if want else [cfg.get("translate_provider"), cfg.get("last_provider"), "deepseek", "gemini", "openai", "claude"]
    for p in order:
        if p in PROVIDERS and (keys.get(p) or env.get(p)):
            model = (cfg.get("models") or {}).get(p) or PROVIDERS[p]["model"]
            return p, (keys.get(p) or env.get(p)).strip(), model
    return (want or "deepseek"), "", ""


SYSTEM = """You translate Traditional Chinese subtitles of Path of Exile / Path of Exile 2 gaming videos by the Taiwanese creator DevilCat (惡魔貓) into natural, concise English subtitles.

Rules:
1. Return ONLY JSON: {"t":[{"id":<id>,"en":"<english>","note":"<optional>"}]} with exactly one entry for every id you are given, in the same order.
2. The Chinese was split for timing, so one sentence often spans several consecutive cues. Understand the whole sentence, translate it, then split the English across those same cues in order, so each cue's English matches what is spoken during that cue. Never merge two cues into one, never leave a cue empty (a short filler like "Yeah," or "So..." is fine).
3. Sound like a natural, casual English-speaking gaming YouTuber. Keep each cue short (ideally under 45 characters). Translate meaning, not word-for-word.
4. Use official Path of Exile English names. The glossary is authoritative when the Chinese word is used as a game term (if it is just an ordinary phrase, translate it normally). Keep English already in the Chinese (Build, DPS, Boss) and numbers/version numbers (0.5, 1.0) unchanged.
5. The Chinese came from speech recognition and may contain mis-heard words. Use context and game knowledge to translate what was meant. When you had to guess, put a short Chinese note in "note" (e.g. "原文「浴火師」應為「獄火師」"). Otherwise omit "note".
6. Do not add explanations, quotes or translator comments in "en"."""


def build_prompt(batch, context, glossary):
    g = "\n".join(f"{zh} = {en}" for zh, en in glossary) or "(none)"
    ctx = "\n".join(f"{c['zh']}" for c in context) or "(start of video)"
    items = "\n".join(f"{c['id']}\t{c['zh']}" for c in batch)
    return (f"Glossary (Chinese = official English):\n{g}\n\n"
            f"Previous lines for context only (do not translate):\n{ctx}\n\n"
            f"Cues to translate (id<TAB>Chinese):\n{items}")


def _post(url, body, headers, timeout=180):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers=dict({"Content-Type": "application/json"}, **headers), method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def call_ai(provider, key, model, prompt, system=SYSTEM):
    if provider == "claude":
        body = {"model": model, "max_tokens": 8000, "temperature": 0.3, "system": system,
                "messages": [{"role": "user", "content": prompt}]}
        d = _post(PROVIDERS["claude"]["url"], body, {"x-api-key": key, "anthropic-version": "2023-06-01"})
        return "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
    if provider == "gemini":
        url = PROVIDERS["gemini"]["url"].format(model=model)
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"}}
        d = _post(url, body, {"x-goog-api-key": key})
        return "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
    body = {"model": model, "temperature": 0.3, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    d = _post(PROVIDERS[provider]["url"], body, {"Authorization": "Bearer " + key})
    return d["choices"][0]["message"]["content"]


def parse_reply(txt):
    txt = txt.strip()
    m = re.search(r"\{.*\}", txt, re.S)
    d = json.loads(m.group(0) if m else txt)
    rows = d.get("t") if isinstance(d, dict) else d
    out = {}
    for r in rows or []:
        try:
            out[int(r["id"])] = (str(r.get("en", "")).strip(), str(r.get("note", "") or "").strip())
        except Exception:
            continue
    return out


class Translator:
    def __init__(self, provider, key, model, glossary, call=None):
        self.provider, self.key, self.model, self.glossary = provider, key, model, glossary
        self.call = call or (lambda prompt: call_ai(provider, key, model, prompt))
        self.dead = ""                                  # 連線完全失敗時，其他批次直接停止

    def batch(self, items, context):
        """翻一批；缺了的 id 會再補翻一次。回傳 {id: (en, note)}。"""
        want = [c["id"] for c in items]
        got = {}
        todo = items
        neterr = 0
        for attempt in range(4):
            if self.dead:
                raise RuntimeError(self.dead)
            try:
                res = parse_reply(self.call(build_prompt(todo, context, self.glossary)))
            except urllib.error.HTTPError as e:
                code = e.code
                msg = e.read().decode("utf-8", "replace")[:300]
                if code in (401, 403):
                    raise RuntimeError(f"金鑰無效或沒有權限（HTTP {code}）。請在工具裡重新設定 AI 金鑰。\n{msg}")
                if code == 402:
                    raise RuntimeError(f"AI 帳戶餘額不足（HTTP 402），請到 {PROVIDERS[self.provider]['name']} 儲值。")
                say(f"提醒：AI 伺服器忙碌（HTTP {code}），{5 * (attempt + 1)} 秒後重試…")
                time.sleep(5 * (attempt + 1))
                continue
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                neterr += 1
                if neterr >= 3:
                    self.dead = (f"連不上 {PROVIDERS[self.provider]['name']} 的伺服器（{e}）。"
                                 "請確認網路、防火牆或 VPN，稍後再試。")
                    raise RuntimeError(self.dead)
                say(f"提醒：連線失敗，{5 * (attempt + 1)} 秒後重試…")
                time.sleep(5 * (attempt + 1))
                continue
            except (ValueError, KeyError, IndexError, TypeError):
                say("提醒：AI 回覆格式不對，重試…")
                continue
            got.update({k: v for k, v in res.items() if k in want and v[0]})
            todo = [c for c in items if c["id"] not in got]
            if not todo:
                break
            if len(todo) > 12:                       # 漏太多就切小一點重來
                todo = todo[:12]
        return got


def translate(cues, tr, progress=say):
    batches = [cues[i:i + BATCH] for i in range(0, len(cues), BATCH)]
    total, done = len(cues), 0
    results = {}

    def run(i):
        b = batches[i]
        ctx = cues[max(0, i * BATCH - CONTEXT):i * BATCH]
        return tr.batch(b, ctx)

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for got in ex.map(run, range(len(batches))):
            results.update(got)
            done = min(total, done + BATCH)
            progress(f"翻譯進度 {done}/{total}")
    return results


def out_folder(src, out_dir=""):
    """回傳 (影片名稱, 輸出資料夾)：每支影片放自己的資料夾。"""
    stem = re.sub(r"\s*(字幕|繁中|中文)$", "", src.stem)
    folder = re.sub(r'[\\/:*?"<>|]', "_", stem).rstrip(" .") or "未命名"
    if src.parent.name == folder:                       # 字幕已經在自己的影片資料夾裡 → 結果就放旁邊
        return stem, src.parent
    out = Path(out_dir) if out_dir else src.parent / "字幕輸出"
    return stem, out if out.name == folder else out / folder


def main():
    ap = argparse.ArgumentParser(description="SRT 中文 → 英文")
    ap.add_argument("srt")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--provider", default="", choices=["", *PROVIDERS])
    ap.add_argument("--vocab", default=str(BASE / VOCAB_NAME))
    ap.add_argument("--no-bilingual", action="store_true", help="不輸出中英雙語 SRT")
    args = ap.parse_args()

    src = Path(args.srt)
    if not src.exists():
        say(f"找不到檔案：{src}")
        return 2
    cues = read_srt(src)
    if not cues:
        say("錯誤：這個 SRT 裡沒有讀到任何字幕。")
        return 2
    provider, key, model = pick_provider(args.provider or None)
    if not key:
        say(f"缺少 AI 金鑰：請在工具裡按「AI 金鑰」貼上 {PROVIDERS[provider]['name']} 的 API Key。")
        return 3
    text = "".join(c["zh"] for c in cues)
    glossary = load_glossary(args.vocab, text)
    say(f"讀取字幕：{len(cues)} 句　·　使用 {PROVIDERS[provider]['name']}（{model}）　·　術語對照 {len(glossary)} 條")
    say(f"翻譯進度 0/{len(cues)}")
    t0 = time.time()
    try:
        res = translate(cues, Translator(provider, key, model, glossary))
    except RuntimeError as e:
        say(f"錯誤：{e}")
        return 4

    miss, notes = [], []
    for c in cues:
        en, note = res.get(c["id"], ("", ""))
        if not en:
            miss.append(c)
            en = c["zh"]                       # 沒翻到的先保留中文，review 裡會列出來
        c["en"], c["note"] = en, note
        if note:
            notes.append(c)

    stem, out = out_folder(src, args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    en_path = out / f"{stem} 英文.srt"
    write_srt(en_path, cues, lambda c: wrap_en(c["en"]))
    if not args.no_bilingual:
        write_srt(out / f"{stem} 中英雙語.srt", cues, lambda c: c["zh"] + "\n" + re.sub(r"\s+", " ", c["en"]))
    with open(out / f"{stem} 英文.review.txt", "w", encoding="utf-8-sig") as f:
        f.write(f"英文翻譯待確認清單：{src.name}\n使用 {PROVIDERS[provider]['name']}（{model}）\n\n")
        if miss:
            f.write(f"■ 沒有翻譯成功（保留中文）：{len(miss)} 句\n")
            for c in miss:
                f.write(f"  #{c['id']}  {c['time'][:12]}  {c['zh']}\n")
            f.write("\n")
        f.write(f"■ AI 推測原字幕可能有錯字、或沒把握的地方：{len(notes)} 句\n")
        for c in notes:
            f.write(f"  #{c['id']}  {c['time'][:12]}  {c['zh']}\n      → {c['en']}\n      說明：{c['note']}\n")
        if glossary:
            f.write("\n■ 這次使用的術語對照\n")
            for zh, en in glossary:
                f.write(f"  {zh} = {en}\n")
    say(f"輸出檔案：{en_path.name}" + ("" if args.no_bilingual else f"、{stem} 中英雙語.srt"))
    say(f"完成：翻譯 {len(cues) - len(miss)} 句字幕，待確認 {len(miss) + len(notes)} 項，花了 {int(time.time() - t0)} 秒。")
    say(f"輸出資料夾：{out}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    sys.exit(main())
