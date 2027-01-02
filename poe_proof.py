"""AI 校對：辨識完、詞庫替換完之後，把字幕交給 AI（DeepSeek／Gemini…，用翻譯功能同一組金鑰）抓剩下的錯字。

原則（寫在給 AI 的指示裡，也在程式裡把關）：
- 只修「聽錯的字」：同音／近音錯字、遊戲名詞、英文聽錯。不改寫句子、不潤稿、不加標點、不動斷句。
- 口語贅字（對、呃、然後）是真的有講，保留。
- 除了字幕本身，也會告訴 AI：影片名稱、本片一直出現的遊戲名詞、每句「可能聽錯」的地方（詞庫提示、讀音相近的名詞、辨識沒把握）。
- 看完第一遍後，帶著「本片已經修過的錯字」再看第二遍，抓第一遍漏掉的。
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
try:
    import poe_phonetic as Q
except Exception:                      # noqa: BLE001  沒有讀音比對就少給一種提示
    Q = None

BATCH = 45
CTX = 6
WORKERS = 4
PAST = 250                             # 以前改過的錯字最多附幾組（新的優先）

SYSTEM = """你是《流亡黯道》（Path of Exile 1／2）繁體中文遊戲影片字幕的校對員。字幕來自台灣實況主「惡魔貓」的口說，由語音辨識產生，已經套過一輪詞庫修正，但還有辨識錯字。

你的工作：只修正「語音辨識聽錯的字」。
- 會錯的類型：同音或近音錯字（例：倉庫業→倉庫頁、安幣→黯幣、司克瑪→絲克瑪、肉哥→肉鴿、一碰就睡→一碰就碎）、遊戲名詞寫錯、英文或縮寫聽錯（例：SOR→SR、配圖Win→PTW）、殘留的簡體字。
- 參考「遊戲術語」清單：句子裡讀音接近清單裡的詞、而且文意是在講遊戲時，改成清單的寫法。
- 有「講稿」時：講稿是他預先寫好的內容，可用來判斷聽錯的字；但他實際多講或少講的字以字幕為準，不要把講稿的句子搬進來。
- 有「影片名稱」和「本片名詞」時：這支影片大多圍繞這些東西在講，讀音接近的怪詞優先往這些名詞想（名稱本身也可能有同音錯字，例：「是從」其實是「侍從」）。
- 句子後面的〔可能聽錯：甲→乙〕是程式依讀音找到的線索，大約一半是錯的：文意通才改，原句本來就通順就不要動。
- 句子後面的〔他以前改過：甲→乙〕是他自己在別的影片改過的字，通常這裡也要改，文意不通才不改。
- 有「他以前在別的影片改過的錯字」時：同一個詞的其他聽錯寫法也照著修（例：改過「冰蓬→冰噴」，看到「兵噴」「冰捧」也是它）。
- 句子後面的〔辨識沒把握〕代表這句錯的機率較高，多看一眼；不代表一定有錯。
- 常見的聽錯規律（看文意判斷）：數字後面的「低／滴／第」是 D（神聖石的單位，例：3滴→3D）；數字後面的「趴／帕／啪」是 %；講裝備時的「池／石／慈／次」常是「詞」（條石→條詞、滿慈→滿詞）；「界」常是「戒」；「暴力加成」是「暴擊加成」；「四重／四種」在講召喚時是「侍從」。
- 有「本片已修正的錯字」時：其他句子裡同一個詞的其他聽錯寫法也要修。

- 同一個聽錯的詞如果在好幾句出現，每一句都要改。
- 他常用口語暱稱，這些是對的，不要改：冰噴（永凍弩箭的暱稱）、十字弩、點傷、開荒、拓荒、刷圖、打王。

絕對不要：
- 把一個正確的遊戲術語換成另一個術語；只有讀音很接近、而且原本那個詞根本不是術語時才改。
- 把口語簡稱補成全名（「高階增幅」不要改成「高階增幅石」、「深淵迴響」不要改成「深淵迴響之兆」）。
- 改寫、潤飾、換成同義詞、調整語序、補字或刪字（口語的「對」「呃」「然後」「就是」是真的有講，保留）。
- 加標點符號，或改動字和字之間的空格。
- 合併或拆開句子；每一句獨立修正。
- 猜不出來的不要硬改。

輸出格式：只回傳 JSON：{"fix":[{"id":句號,"zh":"修正後的整句","why":"簡短原因","sure":true或false}]}
- 只列出有修改的句子；全部沒問題就回 {"fix":[]}。
- "zh" 是修正後的完整那一句（不是只有改的詞），不要包含〔〕提示。
- 很確定是聽錯時 "sure": true；有點猜的 "sure": false。"""


# 修完之後再看一次，專門找「看起來還是怪怪的」句子，做成逐項確認的題目；猜錯沒關係，所以標準比校對寬
ASK_SYSTEM = """你是《流亡黯道》（Path of Exile 1／2）繁體中文遊戲影片字幕的檢查員。字幕來自台灣實況主「惡魔貓」的口說，由語音辨識產生，已經自動修過一輪，但還剩下不少聽錯的字。

你的工作：挑出「很可能還有字聽錯」的句子，讓他本人聽原音確認。你不會直接改字幕，所以猜不出正確答案的也要挑出來。
要挑的：
- 有一段字湊在一起不成詞、不像人會說的話（例：莊怒、消卸成、攻勢之物、八池探險）。
- 單看是正常的詞，但放在這句、這段話題裡不通（例：講裝備時出現「暴力加成」「電腦滿了」「戰王」；「跟線路戰鬥狀態」）。
- 遊戲名詞、技能、裝備、人名寫法怪怪的，或是同一個東西前後寫法不一樣。
- 數字、單位接起來不合理（例：加一拳法、八九十魔的damage、召喚88攻施速）。
- 兩位數的 28、38…98：常常是「二十趴、三十趴…九十趴」聽錯，講加成或機率時要挑，options 第一個給 20%、30%…90%（例：提升28移動速度→提升20%移動速度）；講金額、等級、件數時不用。
- 句子後面有〔他以前改過〕〔可能聽錯〕〔辨識沒把握〕的，多看一眼；文意通就不用挑。
不要挑的：
- 口語贅字、重複、講到一半、斷句斷在奇怪的地方、沒有標點、語氣詞。
- 他常用的暱稱和簡稱（冰噴、點傷、開荒、刷圖、核平圖、瓦、塗油、猴戲…）和「遊戲用語」清單裡已經寫對的詞。
- 只是空格、大小寫、數字寫法（28／二十八）、他／它 這類不影響意思的差別。

options：依「讀音相近」加上文意，猜他原本說的是什麼，給 1～3 種修正後的整句，最可能的放前面；只改聽錯的那幾個字，其他字照抄。完全猜不出來就給空陣列 []。
why：用十個字以內寫哪裡怪（例：「戰王」不成詞）。

輸出格式：只回傳 JSON：{"ask":[{"id":句號,"options":["修正後的整句"],"why":"哪裡怪"}]}，沒有可疑的就回 {"ask":[]}。"""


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


_CLASS = str.maketrans("ptkqc", "bdgjz")               # 送氣、不送氣視為同一個聲母


class SoundIndex:
    """用讀音找「可能是哪個遊戲名詞」，只當線索給 AI 判斷，不直接改字幕。"""

    def __init__(self, terms):
        self.known, self.idx, self.cache = set(terms), {}, {}
        self.judge = None
        if Q is None or not Q.AVAILABLE or Q.jieba is None:
            return
        self.judge = Q.PhoneticIndex(())
        for t in terms:
            if 2 <= len(t) <= 6 and Q.CJK_RE.fullmatch(t):
                self.idx.setdefault(tuple(map(self._sound, t)), []).append(t)

    def _sound(self, ch):
        if ch not in self.cache:
            a, b = Q._split_syllable(Q._u_umlaut(Q.norm_fuzzy(Q._py(ch)[0])))
            self.cache[ch] = a.translate(_CLASS) + b
        return self.cache[ch]

    def same(self, a, b):
        """兩段字讀音是否相同或很接近。"""
        return bool(self.judge) and len(a) == len(b) and bool(Q.CJK_RE.fullmatch(a) and Q.CJK_RE.fullmatch(b)) \
            and all(self._sound(x) == self._sound(y) for x, y in zip(a, b))

    def common(self, w):
        """是不是日常用語（或是由日常用語組成）。"""
        return bool(self.judge) and self.judge.is_common(w)

    def find(self, text, prefer=()):
        """回傳 [(聽到的, 可能的名詞)]；本片名詞優先，日常兩字詞不列。"""
        out = []
        if not self.judge:
            return out
        for m in Q.CJK_RE.finditer(text):
            run = m.group(0)
            ks = [self._sound(c) for c in run]
            for n in range(6, 1, -1):
                for i in range(len(run) - n + 1):
                    w = run[i:i + n]
                    hit = [t for t in self.idx.get(tuple(ks[i:i + n]), ()) if t != w]
                    if not hit or w in self.known:
                        continue
                    top = [t for t in hit if t in prefer]
                    if n == 2 and not top and self.judge.is_common(w):
                        continue
                    out.append((w, sorted(top or hit)[0]))
        return out


def _mark(hints, unsure, past=()):
    out = ""
    if past:
        out += "〔他以前改過：" + "、".join(f"{a}→{b}" for a, b in past[:3]) + "〕"
    if hints:
        out += "〔可能聽錯：" + "、".join(f"{a}→{b}" for a, b in hints) + "〕"
    if unsure:
        out += "〔辨識沒把握〕"
    return "\t" + out if out else ""


def build_prompt(batch, before, after, terms, script, core=(), title="", topics=(), marks=None, fixed=(), past=()):
    # 固定的部分放最前面（每批都一樣），AI 服務會快取，費用更低
    parts = []
    if core:
        parts.append("惡魔貓常用的遊戲用語（正確寫法）：\n" + "、".join(sorted(core)))
    if title:
        parts.append("影片名稱：" + title)
    if topics:
        parts.append("本片名詞（字幕裡一直出現，或是使用者指定）：\n" + "、".join(topics))
    if script:
        parts.append("講稿（參考用）：\n" + script)
    if fixed:
        parts.append("本片已修正的錯字：\n" + "、".join(f"{a}→{b}" for a, b in fixed))
    if past:
        parts.append("他以前在別的影片改過的錯字（聽錯的→正確；看文意，不是每次都要改）：\n" + "、".join(f"{a}→{b}" for a, b in past))
    if terms:
        parts.append("跟這段字幕讀音或字形接近的遊戲術語（正確寫法）：\n" + "、".join(terms))
    parts.append("前文（只供理解，不要修改）：\n" + ("\n".join(before) or "（影片開頭）"))
    parts.append("要校對的字幕（句號<TAB>內容<TAB>提示，提示不是字幕的一部分）：\n"
                 + "\n".join(f"{i}\t{t}{(marks or {}).get(i, '')}" for i, t in batch))
    parts.append("後文（只供理解，不要修改）：\n" + ("\n".join(after) or "（影片結尾）"))
    return "\n\n".join(parts)


def call(provider, key, model, prompt, system=SYSTEM):
    """沿用翻譯的連線設定（網址、金鑰），系統指示換成校對用的。"""
    if provider == "claude":
        body = {"model": model, "max_tokens": 8000, "temperature": 0.1, "system": system,
                "messages": [{"role": "user", "content": prompt}]}
        d = T._post(T.PROVIDERS["claude"]["url"], body, {"x-api-key": key, "anthropic-version": "2023-06-01"})
        return "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
    if provider == "gemini":
        url = T.PROVIDERS["gemini"]["url"].format(model=model)
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
        d = T._post(url, body, {"x-goog-api-key": key})
        return "".join(x.get("text", "") for x in d["candidates"][0]["content"]["parts"])
    body = {"model": model, "temperature": 0.1, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    d = T._post(T.PROVIDERS[provider]["url"], body, {"Authorization": "Bearer " + key})
    return d["choices"][0]["message"]["content"]


def parse(txt):
    m = re.search(r"\{.*\}", txt.strip(), re.S)
    d = json.loads(m.group(0) if m else txt)
    rows = d.get("fix") if isinstance(d, dict) else d
    out = {}
    for r in rows or []:
        try:
            out[int(r["id"])] = (re.sub(r"\s*〔.*?〕", "", str(r.get("zh", ""))).strip(), str(r.get("why", "") or "").strip(),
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
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        # 口語簡稱會被 AI 補成全名（深淵迴響→深淵迴響之兆）、長名稱會被縮成本片名詞（狩獵場→獵場）
        if tag in ("insert", "delete") and re.search(r"[一-鿿]", a[i1:i2] + b[j1:j2]):
            return False, "補字或刪字，不是聽錯"
    if ratio < 0.6 or changed > max(4, len(a) // 2):
        return False, "改動太多，像在改寫"
    return True, ""


def _sound_fix(old, new, terms, sounds):
    """AI 說沒把握，但換上去的字讀音相同、而且湊成了遊戲名詞（例：埋藏職任→埋藏之刃），就可以放心套用。"""
    a, b = _norm(old), _norm(new)
    if len(a) != len(b):
        return False
    ops = [o for o in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if o[0] != "equal"]
    for _, i1, i2, j1, j2 in ops:
        if not sounds.same(a[i1:i2], b[j1:j2]):
            return False
        if not any(b[x:x + n] in terms.terms and b[x:x + n] not in a
                   for n in range(3, 9) for x in range(max(0, j2 - n), j1 + 1) if x + n <= len(b)):
            return False
    return bool(ops)


def proofread(cues, vocab, script_lines=None, provider=None, progress=print, call_fn=None,
              title="", topics=(), hints=None, low_conf=0.0, passes=2, past=()):
    """cues: [{"start","end","text"}]（就地修改）。回傳 (套用清單, 建議清單, 是否每一批都看完)，
    清單裡都是 (時間, 原句, 新句, 原因)。
    title 影片名稱、topics 本片名詞、hints {第幾句(0 起): [(聽到的, 可能是)]}、low_conf 低於這個信心就提醒 AI 多看一眼、
    past [(聽錯的, 正確的)] 使用者以前改過的錯字。"""
    p, key, model = T.pick_provider(provider)
    if not key and call_fn is None:
        progress("提醒：沒有設定 AI 金鑰，略過 AI 校對（在工具下方「AI 金鑰」設定，跟翻譯共用）。")
        return [], [], False
    fn = call_fn or (lambda prompt: call(p, key, model, prompt))
    terms = Terms(vocab)
    sounds = SoundIndex(terms.core | {t for t, pri in terms.terms.items() if pri >= 2} | set(topics))
    script = ""
    if script_lines:
        script = "\n".join(script_lines)
        if len(script) > 12000:                           # 講稿太長就不附（費用與速度）
            script = ""
    idx = [i for i, c in enumerate(cues) if c["text"].strip()]
    batches = [idx[k:k + BATCH] for k in range(0, len(idx), BATCH)]
    progress(f"AI 校對：{len(idx)} 句，分 {len(batches)} 批看 {passes} 遍，使用 {T.PROVIDERS.get(p, {}).get('name', p)}（{model}）")
    hints = hints or {}
    applied, suggested, complete = [], {}, True

    def run(b, fixed):
        items = [(i + 1, cues[i]["text"]) for i in b]
        before = [cues[i]["text"] for i in range(max(0, b[0] - CTX), b[0])]
        after = [cues[i]["text"] for i in range(b[-1] + 1, min(len(cues), b[-1] + 1 + CTX))]
        text = "".join(t for _, t in items)
        marks = {}
        for i, t in items:
            flat = _norm(t)
            hs = [h for h in hints.get(i - 1, []) if h[0].lower() in flat.lower()]
            hs += [h for h in sounds.find(flat, topics) if h not in hs]
            marks[i] = _mark(hs[:4], cues[i - 1].get("conf", 1.0) < low_conf, [x for x in past if x[0] in flat])
        prompt = build_prompt(items, before, after, terms.pick(text, 120), script, terms.core, title, topics, marks, fixed, past[:PAST])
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
        return None                                       # 這一批沒看成

    def spread():
        """同一個錯字：AI 在某句改了，其他句也有同樣的錯字就一起改（AI 分批看，常常只改到一部分）。"""
        pairs = {}
        for _, old, new, _w in applied:
            for a, b in _swaps(old, new):
                # 字數不同或本來就是日常用語的不擴散（「真的真→石真」會害其他句的「真的真的」被改掉）
                if len(a) == len(b) and a not in terms.core and a not in terms.terms and not sounds.common(a):
                    pairs[a] = b
        for c in cues:
            t = c["text"]
            n = t
            for a, b in pairs.items():
                if a in n.replace(" ", ""):
                    n = re.sub(r"\s*".join(map(re.escape, a)), b, n)
            if n != t:
                c["text"] = n
                applied.append((c["start"], t, n, "同一個錯字，跟其他句一起改"))

    try:
        for k in range(passes):
            fixed = []
            for _, old, new, _w in applied:
                a, b = _norm(old), _norm(new)
                for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                    pair = (a[max(0, i1 - 1):i2 + 1], b[max(0, j1 - 1):j2 + 1])
                    if tag != "equal" and pair not in fixed:
                        fixed.append(pair)
            done = 0
            with ThreadPoolExecutor(WORKERS) as ex:
                for b, res in zip(batches, ex.map(lambda b: run(b, fixed[:80]), batches)):
                    done += 1
                    progress(f"AI 校對進度 {k * len(batches) + done}/{passes * len(batches)}")
                    if res is None:
                        complete = False
                        continue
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
                        if ok and (sure or _sound_fix(old, new, terms, sounds)):
                            cues[i]["text"] = new
                            applied.append((cues[i]["start"], old, new, why))
                            suggested.pop(i, None)
                        else:
                            suggested[i] = (cues[i]["start"], old, new, why or reason or "AI 沒把握")
            spread()
    except RuntimeError as e:
        progress(f"提醒：AI 校對沒有完成（{e}），字幕照常產生。")
        complete = False
        spread()
    progress(f"AI 校對完成：自動修正 {len(applied)} 句，建議 {len(suggested)} 句（請看報告）")
    return applied, list(suggested.values()), complete


def parse_asks(txt):
    m = re.search(r"\{.*\}", txt.strip(), re.S)
    d = json.loads(m.group(0) if m else txt)
    out = {}
    for r in (d.get("ask") if isinstance(d, dict) else d) or []:
        try:
            opts = [re.sub(r"\s*〔.*?〕", "", str(x)).strip() for x in (r.get("options") or [])]
            out[int(r["id"])] = [x for x in opts if x], str(r.get("why", "") or "").strip()
        except Exception:                                 # noqa: BLE001
            continue
    return out


def find_doubts(cues, vocab, provider=None, progress=print, call_fn=None, title="", topics=(), hints=None, low_conf=0.0,
                fixed=(), past=()):
    """校對完再看一次，挑出可能還有錯的句子給使用者確認；不改字幕。
    回傳 ([(第幾句, 可能的整句清單, 哪裡怪)], 是否整份都看完)；中途連不上 AI 就回傳已經看完的部分。"""
    p, key, model = T.pick_provider(provider)
    if not key and call_fn is None:
        return [], False
    fn = call_fn or (lambda prompt: call(p, key, model, prompt, ASK_SYSTEM))
    terms = Terms(vocab)
    idx = [i for i, c in enumerate(cues) if c["text"].strip()]
    batches = [idx[k:k + BATCH] for k in range(0, len(idx), BATCH)]
    hints, done = hints or {}, [0]

    def run(b):
        text = _norm("".join(cues[i]["text"] for i in b))
        marks = {}
        for i in b:
            flat = _norm(cues[i]["text"])
            marks[i + 1] = _mark([h for h in hints.get(i, []) if h[0].lower() in flat.lower()][:4],
                                 cues[i].get("conf", 1.0) < low_conf, [x for x in past if x[0] in flat])
        prompt = build_prompt([(i + 1, cues[i]["text"]) for i in b],
                              [cues[i]["text"] for i in range(max(0, b[0] - CTX), b[0])],
                              [cues[i]["text"] for i in range(b[-1] + 1, min(len(cues), b[-1] + 1 + CTX))],
                              terms.pick(text, 120), "", terms.core, title, topics, marks, fixed, past[:PAST])
        for _ in range(3):
            try:
                r = parse_asks(fn(prompt))
                done[0] += 1
                progress(f"AI 找可疑的句子 {done[0]}/{len(batches)}")
                return {i: r[i + 1] for i in b if i + 1 in r}
            except urllib.error.HTTPError as e:
                if e.code in (401, 402, 403):
                    return {}
            except (ValueError, KeyError, IndexError, TypeError, AttributeError, OSError):
                continue
        return {}

    out = []
    with ThreadPoolExecutor(WORKERS) as ex:
        for res in ex.map(run, batches):
            out += [(i, opts, why) for i, (opts, why) in sorted(res.items())]
    return out, done[0] == len(batches)
