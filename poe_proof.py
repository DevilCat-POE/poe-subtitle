"""AI 校對：辨識完、詞庫替換完之後，把字幕交給 AI（DeepSeek／Gemini…，用翻譯功能同一組金鑰）抓剩下的錯字。

原則（寫在給 AI 的指示裡，也在程式裡把關）：
- 只修「聽錯的字」：同音／近音錯字、遊戲名詞、英文聽錯。不改寫句子、不潤稿、不加標點、不動斷句。
- 口語贅字（對、呃、然後）是真的有講，保留。
- AI 沒把握的、或改動幅度太大的（像在改寫），不自動套用，只列進 review 報告「AI 建議」讓你決定。
- 有講稿時一起給 AI 參考。
- AI 連不上、金鑰錯、餘額不足時，字幕照常產生，只是少了這一步。
"""
import csv
import difflib
import json
import re
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import poe_translate as T

BATCH = 45
CTX = 6
WORKERS = 4

SYSTEM = """你是《流亡黯道》（Path of Exile 1／2）繁體中文遊戲影片字幕的校對員。字幕來自台灣實況主「惡魔貓」的口說，由語音辨識產生，已經套過一輪詞庫修正，但還有辨識錯字。

你的工作：只修正「語音辨識聽錯的字」。
- 會錯的類型：同音或近音錯字（例：倉庫業→倉庫頁、安幣→黯幣、司克瑪→絲克瑪、肉哥→肉鴿、一碰就睡→一碰就碎）、遊戲名詞寫錯、英文或縮寫聽錯（例：SOR→SR、配圖Win→PTW）、殘留的簡體字。
- 參考「遊戲術語」清單：句子裡讀音接近清單裡的詞、而且文意是在講遊戲時，改成清單的寫法。
- 有「講稿」時：講稿是他預先寫好的內容，可用來判斷聽錯的字；但他實際多講或少講的字以字幕為準，不要把講稿的句子搬進來。

- 同一個聽錯的詞如果在好幾句出現，每一句都要改。
- 他常用口語暱稱，這些是對的，不要改：冰噴（永凍弩箭的暱稱）、十字弩、點傷、開荒、拓荒、刷圖、打王。

絕對不要：
- 把一個正確的遊戲術語換成另一個術語（例：冰噴彈藥 不要改成 冰雹彈藥，那是不同的技能）；只有讀音很接近、而且原本那個詞根本不是術語時才改。
- 改寫、潤飾、換成同義詞、調整語序、補字或刪字（口語的「對」「呃」「然後」「就是」是真的有講，保留）。
- 加標點符號，或改動字和字之間的空格。
- 合併或拆開句子；每一句獨立修正。
- 猜不出來的不要硬改。

輸出格式：只回傳 JSON：{"fix":[{"id":句號,"zh":"修正後的整句","why":"簡短原因","sure":true或false}]}
- 只列出有修改的句子；全部沒問題就回 {"fix":[]}。
- "zh" 是修正後的完整那一句（不是只有改的詞）。
- 很確定是聽錯時 "sure": true；有點猜的 "sure": false。"""


# ───────────── 遊戲術語：從詞庫挑跟這批字幕有關的 ─────────────
class Terms:
    def __init__(self, vocab):
        self.terms = {}                                   # 詞 → 優先度
        self.core = set()                                 # 你自己整理過的用語（錯字規則的正確寫法、人工詞彙），每批都附
        paths = []
        if vocab and Path(vocab).exists():
            paths.append(Path(vocab))
            paths += sorted(Path(vocab).parent.glob("*術語補充*.csv"))
        for p in paths:
            try:
                with open(p, encoding="utf-8-sig") as f:
                    for r in csv.DictReader(f):
                        zh = (r.get("繁體中文") or "").strip()
                        game, typ = r.get("遊戲", ""), r.get("類型", "")
                        if "火炬" in game or not (2 <= len(zh) <= 10) or not re.search(r"[一-鿿]", zh):
                            continue
                        pri = 3 if typ in ("人工詞彙", "誤聽修正", "英文誤聽") else 2 if "2" in game else 1
                        if typ in ("人工詞彙", "誤聽修正", "英文誤聽") and not p.name.startswith(("poe2db", "poedb")) \
                                and len(zh) <= 6 and not re.search(r"\d", zh):
                            self.core.add(zh)
                        self.terms[zh] = max(pri, self.terms.get(zh, 0))
            except Exception:                             # noqa: BLE001
                continue
        cnt = {}
        for t in self.terms:
            for g in {t[i:i + 2] for i in range(len(t) - 1)}:
                cnt[g] = cnt.get(g, 0) + 1
        lim = max(30, len(self.terms) // 150)             # 太常見的雙字（傷害、增加…）不拿來當線索
        self.common = {g for g, n in cnt.items() if n > lim}

    def pick(self, text, limit=160):
        """挑出「跟字幕裡某段很像、但寫法不同」的術語（最可能是聽錯的正確寫法），給 AI 當近音參考。"""
        grams = {text[i:i + 2] for i in range(len(text) - 1)}
        near = []
        for t, pri in self.terms.items():
            if len(t) < 3 or t in text:
                continue
            bg = [t[i:i + 2] for i in range(len(t) - 1)]
            hit = [g for g in bg if g in grams and g not in self.common]
            if not hit:
                continue
            # 在字幕裡找跟這個詞最像的一段，至少一半以上的字對得上才算
            best = 0.0
            for g in hit[:3]:
                for m in re.finditer(re.escape(g), text):
                    a = max(0, m.start() - len(t))
                    seg = text[a:m.end() + len(t)]
                    sm = difflib.SequenceMatcher(None, t, seg, autojunk=False)
                    best = max(best, sum(b.size for b in sm.get_matching_blocks()) / len(t))
            if best >= 0.6:
                near.append((pri + best * 2 + len(hit), t))
        near.sort(key=lambda x: (-x[0], -len(x[1])))
        return [t for _, t in near[:limit]]


def build_prompt(batch, before, after, terms, script, core=()):
    # 固定的部分放最前面（每批都一樣），AI 服務會快取，費用更低
    parts = []
    if core:
        parts.append("惡魔貓常用的遊戲用語（正確寫法）：\n" + "、".join(sorted(core)))
    if script:
        parts.append("講稿（參考用）：\n" + script)
    if terms:
        parts.append("跟這段字幕讀音或字形接近的遊戲術語（正確寫法）：\n" + "、".join(terms))
    parts.append("前文（只供理解，不要修改）：\n" + ("\n".join(before) or "（影片開頭）"))
    parts.append("要校對的字幕（句號<TAB>內容）：\n" + "\n".join(f"{i}\t{t}" for i, t in batch))
    parts.append("後文（只供理解，不要修改）：\n" + ("\n".join(after) or "（影片結尾）"))
    return "\n\n".join(parts)


def call(provider, key, model, prompt):
    """沿用翻譯的連線設定（網址、金鑰），系統指示換成校對用的。"""
    if provider == "claude":
        body = {"model": model, "max_tokens": 8000, "temperature": 0.1, "system": SYSTEM,
                "messages": [{"role": "user", "content": prompt}]}
        d = T._post(T.PROVIDERS["claude"]["url"], body, {"x-api-key": key, "anthropic-version": "2023-06-01"})
        return "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
    if provider == "gemini":
        url = T.PROVIDERS["gemini"]["url"].format(model=model)
        body = {"systemInstruction": {"parts": [{"text": SYSTEM}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
        d = T._post(url, body, {"x-goog-api-key": key})
        return "".join(x.get("text", "") for x in d["candidates"][0]["content"]["parts"])
    body = {"model": model, "temperature": 0.1, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
    d = T._post(T.PROVIDERS[provider]["url"], body, {"Authorization": "Bearer " + key})
    return d["choices"][0]["message"]["content"]


def parse(txt):
    m = re.search(r"\{.*\}", txt.strip(), re.S)
    d = json.loads(m.group(0) if m else txt)
    rows = d.get("fix") if isinstance(d, dict) else d
    out = {}
    for r in rows or []:
        try:
            out[int(r["id"])] = (str(r.get("zh", "")).strip(), str(r.get("why", "") or "").strip(),
                                 bool(r.get("sure", True)))
        except Exception:                                 # noqa: BLE001
            continue
    return out


def _norm(t):
    return re.sub(r"\s+", "", t)


def _swaps(old, new):
    """被換掉的片段，連同前後字組成至少 3 字的「錯字→正字」配對（單字差異如 動→凍 也能找到 永動弩→永凍弩）。"""
    a, b = _norm(old), _norm(new)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal" or i2 == i1:
            continue
        for l, r in ((2, 0), (1, 1), (0, 2)):
            if i1 - l < 0 or i2 + r > len(a) or j1 - l < 0 or j2 + r > len(b):
                continue
            x, y = a[i1 - l:i2 + r], b[j1 - l:j2 + r]
            if len(x) >= 3:
                out.append((x, y))
    return out


def touches_term(old, new, terms):
    """AI 把原句裡「本來就是正確術語」的詞改掉了嗎？（例：冰噴→冰雹）"""
    a = _norm(old)
    known = terms.core | set(terms.terms)
    sm = difflib.SequenceMatcher(None, a, _norm(new), autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal" or i2 == i1:
            continue
        for t in known:
            if len(t) >= 2 and t in a:
                k = a.find(t)
                while k != -1:
                    if k < i2 and i1 < k + len(t):        # 改動碰到這個術語
                        return t
                    k = a.find(t, k + 1)
    return None


def judge(old, new):
    """程式把關：像改寫的就不自動套用。回傳 (能不能自動套用, 原因)。"""
    a, b = _norm(old), _norm(new)
    if not b or a == b:
        return False, "沒有變"
    if re.search(r"[，。！？、；：,.!?;:「」（）()]", new) and not re.search(r"[，。！？、；：,.!?;:「」（）()]", old):
        return False, "加了標點"
    ratio = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    changed = sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in
                  difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if tag != "equal")
    if abs(len(a) - len(b)) > max(2, len(a) // 4):
        return False, "字數差太多，像在改寫"
    if ratio < 0.6 or changed > max(4, len(a) // 2):
        return False, "改動太多，像在改寫"
    return True, ""


def proofread(cues, vocab, script_lines=None, provider=None, progress=print, call_fn=None):
    """cues: [{"start","end","text"}]（就地修改）。回傳 (套用清單, 建議清單)，都是 (時間, 原句, 新句, 原因)。"""
    p, key, model = T.pick_provider(provider)
    if not key and call_fn is None:
        progress("提醒：沒有設定 AI 金鑰，略過 AI 校對（在工具下方「AI 金鑰」設定，跟翻譯共用）。")
        return [], []
    fn = call_fn or (lambda prompt: call(p, key, model, prompt))
    terms = Terms(vocab)
    script = ""
    if script_lines:
        script = "\n".join(script_lines)
        if len(script) > 12000:                           # 講稿太長就不附（費用與速度）
            script = ""
    idx = [i for i, c in enumerate(cues) if c["text"].strip()]
    batches = [idx[k:k + BATCH] for k in range(0, len(idx), BATCH)]
    progress(f"AI 校對：{len(idx)} 句，分 {len(batches)} 批，使用 {T.PROVIDERS.get(p, {}).get('name', p)}（{model}）")

    def run(b):
        items = [(i + 1, cues[i]["text"]) for i in b]
        before = [cues[i]["text"] for i in range(max(0, b[0] - CTX), b[0])]
        after = [cues[i]["text"] for i in range(b[-1] + 1, min(len(cues), b[-1] + 1 + CTX))]
        text = "".join(t for _, t in items)
        prompt = build_prompt(items, before, after, terms.pick(text, 120), script, terms.core)
        for attempt in range(3):
            try:
                return parse(fn(prompt))
            except urllib.error.HTTPError as e:
                if e.code in (401, 402, 403):
                    raise RuntimeError(f"AI 服務回應 HTTP {e.code}（金鑰或餘額問題）")
            except (urllib.error.URLError, TimeoutError, OSError):
                if attempt == 2:
                    raise RuntimeError("連不上 AI 服務")
            except (ValueError, KeyError, IndexError, TypeError):
                continue
        return {}

    applied, suggested = [], []
    done = 0
    try:
        with ThreadPoolExecutor(WORKERS) as ex:
            for b, res in zip(batches, ex.map(run, batches)):
                done += 1
                progress(f"AI 校對進度 {done}/{len(batches)}")
                for i in b:
                    if i + 1 not in res:
                        continue
                    new, why, sure = res[i + 1]
                    old = cues[i]["text"]
                    ok, reason = judge(old, new)
                    if reason == "沒有變":
                        continue
                    hit = touches_term(old, new, terms) if ok else None
                    if hit:
                        ok, reason = False, f"原句的「{hit}」本來就是正確用語，AI 想改掉它"
                    if ok and sure:
                        cues[i]["text"] = new
                        applied.append((cues[i]["start"], old, new, why))
                    else:
                        suggested.append((cues[i]["start"], old, new, why or reason or "AI 沒把握"))
    except RuntimeError as e:
        progress(f"提醒：AI 校對沒有完成（{e}），字幕照常產生。")
    # 同一個錯字：AI 在某句改了，其他句也有同樣的錯字就一起改（AI 分批看，常常只改到一部分）
    pairs = {}
    for _, old, new, _w in applied:
        for a, b in _swaps(old, new):
            if b and a not in terms.core and a not in terms.terms:
                pairs[a] = b
    for i, c in enumerate(cues):
        t = c["text"]
        n = t
        for a, b in pairs.items():
            if a in n.replace(" ", ""):
                n = re.sub(r"\s*".join(map(re.escape, a)), b, n)
        if n != t:
            c["text"] = n
            applied.append((c["start"], t, n, "同一個錯字，跟其他句一起改"))
    progress(f"AI 校對完成：自動修正 {len(applied)} 句，建議 {len(suggested)} 句（請看報告）")
    return applied, suggested
