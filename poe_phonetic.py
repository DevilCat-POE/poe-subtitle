# -*- coding: utf-8 -*-
"""讀音比對：抓被 Whisper 聽成「讀音相同的一般詞」的遊戲名詞。

做法：把詞庫裡的中文名詞（長度 ≥3）轉成無聲調拼音建索引，
再對字幕文字做滑動視窗，找「讀音相同、但字不一樣」的片段。
  * 嚴格讀音（只差字、拼音完全相同）且長度 ≥4、片段不是常見詞 → 自動替換
  * 其餘（長度 3、或要模糊正規化才相同） → 只提示，寫進 review.txt
「本片關鍵字」（使用者指定、或從講稿抓出來的主角名詞）另外走 KeywordMatcher，比對寬鬆很多：
  * 第一級：模糊正規化後讀音相同 → 自動替換
  * 第二級（限 3 字以上）：只有一個字的聲母或韻母不同 → 也自動替換
沒裝 pypinyin／jieba 時整個功能自動略過，不影響其他功能。
"""
import re

CJK = "\u4e00-\u9fff"
CJK_RE = re.compile(f"[{CJK}]+")

try:
    from pypinyin import lazy_pinyin
except Exception:                       # 沒裝就略過
    lazy_pinyin = None
try:
    import jieba
    jieba.setLogLevel(60)
    from jieba import dt as _jdt
except Exception:
    jieba = None
    _jdt = None
try:
    from opencc import OpenCC
    _t2s = OpenCC("t2s").convert
except Exception:
    _t2s = lambda s: s

AVAILABLE = lazy_pinyin is not None

# 常見詞白名單：片段是這些詞（或由它們組成）時不自動替換。
# 由評估資料中「誤傷」的例子手動維護；jieba 詞頻判斷之外的補充。
COMMON_WORDS = set("""
重鑄 師從
""".split())

# 這些名詞太像日常用語，只提示、不自動替換
NEVER_AUTO = set("""
噬亡者
""".split())

_INITIALS = [("zh", "z"), ("ch", "c"), ("sh", "s")]


def norm_strict(p):
    return p


def norm_fuzzy(p):
    """模糊正規化：翹舌／平舌、n/l/r、前後鼻音合併。"""
    for a, b in _INITIALS:
        if p.startswith(a):
            p = b + p[len(a):]
            break
    if p[:1] in ("n", "r"):
        p = "l" + p[1:]
    for a, b in (("ing", "in"), ("eng", "en"), ("ang", "an")):
        if p.endswith(a):
            p = p[:-len(a)] + b
            break
    return p


def _py(s):
    return lazy_pinyin(list(s))


class PhoneticIndex:
    def __init__(self, terms, min_len=3, max_len=8):
        """terms：純中文詞條 → 英文（Vocab.terms）。"""
        self.strict = {}
        self.fuzzy = {}
        self.terms = set()
        self.lens = set()
        if not AVAILABLE:
            return
        if jieba is not None:
            jieba.initialize()             # 先載入詞典，之後查詞頻才有資料
        for t in terms:
            if not (min_len <= len(t) <= max_len) or not re.fullmatch(f"[{CJK}]+", t):
                continue
            py = _py(t)
            if len(py) != len(t):
                continue
            self.terms.add(t)
            self.lens.add(len(t))
            self.strict.setdefault(" ".join(py), []).append(t)
            self.fuzzy.setdefault(" ".join(norm_fuzzy(p) for p in py), []).append(t)

    def _single_common(self, c):
        """單字是不是高頻字（是、的、我…）：只差這種字的替換不可靠，降成提示。"""
        if _jdt is None:
            return False
        f = _jdt.FREQ.get(_t2s(c), 0)
        return f / (_jdt.total or 1) * 1e6 >= COMMON_SINGLE_PPM

    def is_common(self, w):
        """片段是不是日常常見詞（jieba 詞典裡每一段都是詞，且詞頻夠高）。"""
        if w in COMMON_WORDS:
            return True
        if _jdt is None:
            return False
        s = _t2s(w)
        segs = jieba.lcut(s, HMM=False)
        tot = _jdt.total or 1
        for x in segs:
            f = _jdt.FREQ.get(x, 0)
            need = COMMON_SINGLE_PPM if len(x) == 1 else COMMON_MIN_PPM
            if not f or f / tot * 1e6 < need:
                return False
        return True

    def scan(self, text):
        """回傳 [(起, 迄, 片段, 名詞, 等級)]；等級 'auto'（自動替換）或 'hint'（提示）。不重疊，優先長的。"""
        if not self.strict:
            return []
        out = []
        for m in CJK_RE.finditer(text):
            run, st = m.group(0), m.start()
            if len(run) < 3:
                continue
            py = _py(run)
            if len(py) != len(run):
                continue
            fz = [norm_fuzzy(p) for p in py]
            # 已經是詞庫名詞的位置不動
            covered = [False] * len(run)
            for L in self.lens:
                for i in range(len(run) - L + 1):
                    if run[i:i + L] in self.terms:
                        for k in range(i, i + L):
                            covered[k] = True
            cands = []
            for L in sorted(self.lens, reverse=True):
                for i in range(len(run) - L + 1):
                    if any(covered[i:i + L]):
                        continue
                    w = run[i:i + L]
                    ks = " ".join(py[i:i + L])
                    hit = self.strict.get(ks)
                    level = None
                    if hit:
                        level = "strict"
                    else:
                        hit = self.fuzzy.get(" ".join(fz[i:i + L]))
                        if hit:
                            level = "fuzzy"
                    if not hit:
                        continue
                    hit = [t for t in hit if t != w]
                    if not hit:
                        continue
                    cands.append((L, i, w, hit[0], level, len(hit)))
            used = [False] * len(run)
            for L, i, w, t, level, nh in sorted(cands, key=lambda c: (-c[0], c[1])):
                if any(used[i:i + L]):
                    continue
                for k in range(i, i + L):
                    used[k] = True
                if level == "hint_skip":
                    continue
                diff = [a for a, b in zip(w, t) if a != b]
                only_common_chars = bool(diff) and all(self._single_common(c) for c in diff)
                if level == "fuzzy" or only_common_chars:
                    if self.is_common(w):          # 提示也要避開日常用語，不然使用者看不完
                        continue
                auto = (level == "strict" and not only_common_chars and L >= AUTO_MIN_LEN and nh == 1
                        and t not in NEVER_AUTO and not self.is_common(w))
                out.append((st + i, st + i + L, w, t, "auto" if auto else "hint"))
        return sorted(out)


COMMON_MIN_PPM = 5.0        # 多字詞：詞頻（百萬分之）達此值才算常見詞
COMMON_SINGLE_PPM = 100.0   # 單字：只有「是、的、我」這類高頻字才算
AUTO_MIN_LEN = 3


# ───────────────────── 本片關鍵字 ─────────────────────
KW_SPLIT_RE = re.compile(r"[,，、;；|／/\s]+")
_ALL_INITIALS = ("zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l", "g", "k", "h",
                 "j", "q", "x", "r", "z", "c", "s", "y", "w")
# 送氣／不送氣（b/p、d/t、g/k、j/q、z/c）是 Whisper 很常混的一組，第二級比對時視為同一個聲母
_ASPIRATE = str.maketrans("ptkqc", "bdgjz")


# Whisper 常拿另一個讀音的字來寫（例如把「侍從」寫成「四重」，重唸 chong）
_OTHER_READINGS = {"重": ("chong",), "長": ("zhang",), "行": ("hang",), "藏": ("zang",), "傳": ("zhuan",),
                   "調": ("diao",), "彈": ("tan",), "降": ("xiang",), "校": ("jiao",), "還": ("huan",)}


def parse_keywords(text):
    """「囚神杵,侍從、鬃豬」→ ['囚神杵', '侍從', '鬃豬']（逗號、頓號、空白、換行都可分隔，重複的只留一個）。"""
    out = []
    for w in KW_SPLIT_RE.split(text or ""):
        w = w.strip("「」『』\"'。.")
        if w and w not in out:
            out.append(w)
    return out


def script_keywords(text, terms, pidx=None, top=15, min_count=2):
    """從講稿找出現次數最多的遊戲名詞（詞庫裡的詞）。長詞優先，不重複計算；日常用語不算。"""
    terms = {t for t in terms if 2 <= len(t) <= 8 and re.fullmatch(f"[{CJK}]+", t)}
    lens = sorted({len(t) for t in terms}, reverse=True)
    count, order = {}, {}
    for run in CJK_RE.findall(text):
        i = 0
        while i < len(run):
            for L in lens:
                w = run[i:i + L]
                if len(w) == L and w in terms:
                    count[w] = count.get(w, 0) + 1
                    order.setdefault(w, len(order))
                    i += L
                    break
            else:
                i += 1
    # 不收：我的…這類開頭、詞綴／數值類的泛用詞、日常用語
    good = [w for w, n in count.items()
            if n >= min_count
            and not w.startswith(("我", "你", "這", "那"))
            and not w.endswith(("詞", "率", "度", "加成"))
            and not (pidx and pidx.is_common(w))]
    return sorted(good, key=lambda w: (-count[w], -len(w), order[w]))[:top]


def _u_umlaut(p):
    """j/q/x/y 後面的 u 其實是 ü（qu 和 zhu 的韻母不一樣）。"""
    return p[0] + "v" + p[2:] if p[:1] in ("j", "q", "x", "y") and p[1:2] == "u" else p


def _split_syllable(p):
    for a in _ALL_INITIALS:
        if p.startswith(a):
            return a, p[len(a):]
    return "", p


def _close_syllable(a, b):
    """兩個模糊正規化後的音節：聲母或韻母至少一邊相同。"""
    ia, fa = _split_syllable(a)
    ib, fb = _split_syllable(b)
    return ia.translate(_ASPIRATE) == ib.translate(_ASPIRATE) or fa == fb


def _same_loose(a, b):
    """只差送氣與否也算相同（第二級用）。"""
    ia, fa = _split_syllable(a)
    ib, fb = _split_syllable(b)
    return fa == fb and ia.translate(_ASPIRATE) == ib.translate(_ASPIRATE)


class KeywordMatcher:
    """本片關鍵字的寬鬆讀音比對。關鍵字不在詞庫也能用；2～8 個中文字的才做比對。"""

    def __init__(self, keywords, known=(), avoid=(), near_min=3):
        """near_min：關鍵字至少幾個字才允許「差一個聲母或韻母」。"""
        self.near_min = near_min
        self.words = []                       # (關鍵字, [每個字的可能讀音])
        self.known = set(known)
        self.avoid = set(avoid)               # 一定不改的常用詞
        if not AVAILABLE or jieba is None:    # 沒有 jieba 就無法避開常見詞，寧可不自動改
            return
        jieba.initialize()
        self._judge = PhoneticIndex(())
        for k in sorted(set(keywords), key=lambda k: (-len(k), k)):
            if 2 <= len(k) <= 8 and re.fullmatch(f"[{CJK}]+", k):
                self.words.append((k, self._readings(k)))
        self.known.update(k for k, _ in self.words)
        self.lens = sorted({len(t) for t in self.known}, reverse=True)

    @staticmethod
    def _readings(s):
        """每個字的讀音集合：單字預設讀音＋整句詞語讀音（多音字，例如「四重」的重念 chong）。"""
        single, phrase = _py(s), lazy_pinyin(s)
        if len(phrase) != len(s):
            phrase = single
        return [{_u_umlaut(norm_fuzzy(x)) for x in (a, b, *_OTHER_READINGS.get(c, ()))}
                for c, a, b in zip(s, single, phrase)]

    def _common_words(self, run):
        """句子裡的日常多字詞位置 [(起, 迄)]。"""
        s = _t2s(run)
        if len(s) != len(run) or _jdt is None:
            return []
        out, pos, tot = [], 0, _jdt.total or 1
        for x in jieba.lcut(s, HMM=False):
            if len(x) > 1 and _jdt.FREQ.get(x, 0) / tot * 1e6 >= COMMON_MIN_PPM:
                out.append((pos, pos + len(x)))
            pos += len(x)
        return out

    def _level(self, w, rd, key, krd):
        """1＝讀音相同；2＝只有一個字差聲母或韻母；None＝不像。"""
        diff = [i for i, (a, b) in enumerate(zip(rd, krd)) if not a & b]
        if not diff:
            return 1
        if len(key) < self.near_min:
            return None
        diff = [i for i in diff if not any(_same_loose(a, b) for a in rd[i] for b in krd[i])]
        exact = sum(1 for a, b in zip(rd, krd) if a & b)
        if len(diff) > 1 or exact < max(1, len(key) - 2):   # 只能差一個音節（送氣不送氣不算），且至少有字完全同音
            return None
        if diff and not any(_close_syllable(a, b) for a in rd[diff[0]] for b in krd[diff[0]]):
            return None
        return 2

    def scan(self, text):
        """回傳 [(起, 迄, 關鍵字)]，不重疊。"""
        out = []
        if not self.words:
            return out
        for m in CJK_RE.finditer(text):
            run, st = m.group(0), m.start()
            if len(run) < 2:
                continue
            rds = self._readings(run)
            common = None
            terms = [(i, i + L) for L in self.lens for i in range(len(run) - L + 1) if run[i:i + L] in self.known]
            cands = []
            for key, krd in self.words:
                L = len(key)
                for i in range(len(run) - L + 1):
                    w, j = run[i:i + L], i + L
                    if w == key:
                        continue
                    lv = self._level(w, rds[i:j], key, krd)
                    if lv is None:
                        continue
                    # 不動已經是遊戲名詞的地方（完全落在片段內、而且和關鍵字同字的除外）
                    if any(a < j and b > i and not (i <= a and b <= j and b - a < L and run[a:b] == key[a - i:b - i])
                           for a, b in terms):
                        continue
                    if w in self.avoid or self._judge.is_common(w):
                        continue
                    wrong = [x for x, y in zip(w, key) if x != y]
                    if L == 2 and len(wrong) == 1 and self._judge._single_common(wrong[0]) and _py(w) != _py(key):
                        continue    # 兩字詞只差「最、的」這種常用字、拼音又不完全一樣，多半是兩個詞黏在一起
                    if common is None:
                        common = self._common_words(run)
                    if any(a < j and b > i and (a < i or b > j) for a, b in common):    # 切到日常詞的一半
                        continue
                    # 第二級：寫法不同的字本身屬於日常詞（例如「求生存」的生存）就不改
                    if lv == 2 and any(i <= a and b <= j and run[a:b] != key[a - i:b - i] for a, b in common):
                        continue
                    same = sum(a == b for a, b in zip(w, key))
                    cands.append((lv, -L, -same, i, key))
            used = [False] * len(run)
            for lv, nl, _, i, key in sorted(cands):
                j = i - nl
                if not any(used[i:j]):
                    used[i:j] = [True] * (j - i)
                    out.append((st + i, st + j, key))
        return sorted(out)
