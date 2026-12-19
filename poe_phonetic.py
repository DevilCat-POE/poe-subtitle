# -*- coding: utf-8 -*-
"""讀音比對：抓被 Whisper 聽成「讀音相同的一般詞」的遊戲名詞。

做法：把詞庫裡的中文名詞（長度 ≥3）轉成無聲調拼音建索引，
再對字幕文字做滑動視窗，找「讀音相同、但字不一樣」的片段。
  * 嚴格讀音（只差字、拼音完全相同）且長度 ≥4、片段不是常見詞 → 自動替換
  * 其餘（長度 3、或要模糊正規化才相同） → 只提示，寫進 review.txt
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
""".split())

# 這些名詞太像日常用語，只提示、不自動替換
NEVER_AUTO = set("""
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
