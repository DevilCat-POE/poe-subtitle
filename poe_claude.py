# -*- coding: utf-8 -*-
"""Claude 校對：讓自己電腦上已經登入的 Claude Code 一次看完整支字幕。

和 poe_proof 分批看不同，整支一起看才能用後面講清楚的地方回頭修前面聽錯的。
- 預設關閉；要自己在工具下方把「AI 校對」切到「Claude」（存在 使用者設定.json 的 ai_claude）。
- 直接執行你安裝的 Claude Code，用它原本的登入，算自己的方案額度；這裡不讀、不存任何登入資料，也不會用到 API 金鑰。
- 找不到、沒登入、額度用完、回答看不懂，都回傳 None，由 poe_subtitle 改用原本的 AI 校對。
"""
import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import poe_proof as F

BASE = Path(__file__).resolve().parent
PART = 1500                              # 一次最多看幾句；太長會寫不完答案
TIMEOUT = 1200

RULES = """你是《流亡黯道》（Path of Exile 1／2）繁體中文影片字幕的校對員。字幕是台灣實況主「惡魔貓」的口說，由語音辨識產生，已套過一輪詞庫，但還有很多聽錯的字。

做法：先讀完整支字幕，弄懂影片在講什麼、反覆出現哪些技能、裝備、詞綴、人名，再從第一句到最後一句逐句校對。同一個東西在後面講清楚了，就回頭修前面聽錯的；同一個詞的各種聽錯寫法都要統一修。

只輸出一個 JSON，前後不要有別的字：{"fix":[{"id":句號,"zh":"修正後整句","sure":true或false}],"doubt":[{"id":句號,"options":["可能的整句"],"why":"哪裡怪"}]}
fix 只列有改的句子；有九成把握 sure 為 true，比較像猜的為 false。doubt 列出覺得有錯但沒辦法確定的句子，會拿去問他本人：options 依讀音和文意猜 1～3 種修正後的整句，最可能的放前面，完全猜不出來就給 []；why 用十個字以內寫哪裡怪。

規則：
- 只修聽錯的字（同音、近音、遊戲名詞、英文或縮寫、簡體殘留）。不改寫、不潤飾、不換同義詞、不加標點、不動空格、不合併或拆開句子。
- 口語贅字（對、呃、然後、就是）真的有講，保留。口語簡稱不要補成全名。暱稱是對的：冰噴、十字弩、點傷、開荒、拓荒、刷圖、打王。
- 句尾〔可能聽錯〕是程式給的線索，約一半是錯的；〔他以前改過〕是他自己改過的字，通常這裡也要改，文意不通才不改。〔…〕都不是字幕內容，不要寫進 zh。
- 句尾〔另一次聽到：…〕是另一個辨識模型聽同一段聲音的結果（沒有空格）。它整體沒有比較準，但兩邊不一樣就表示這裡容易聽錯：
  逐字比較，哪邊放進前後文比較通就用哪邊，也可以兩邊合起來推出真正的發音（例：這邊「賣糖之刃」、另一次「埋藏之刃」→埋藏之刃）。
  數字、多字、少字不一樣時特別注意。兩邊都通、分不出來的放 doubt，把兩種都列進 options。只差語氣詞或是另一次明顯亂聽的就不用管。
- 有「講稿」時只拿來判斷聽錯的字，不要把講稿的句子搬進來。
- 術語清單是正確寫法，讀音接近且文意通才採用。數字後的「低／滴／第」常是 D（神聖石），「趴／帕」常是 %，講裝備時「池／石／慈／次」常是「詞」。
- 原本通順的句子不要動。
- 數字寫法：講數值、等級、屬性、價格時用阿拉伯數字（三十五等→35等），範圍用「~」（六七十趴→60~70%）。「加」接數字（加5力量）照原本的寫法，不要改成「+」。單純的量詞和日常說法（一個、兩孔、一直）不要改。
- 「三十趴」常被聽成 38：整十加 8 的數字後面如果在講百分比，多半是 X0%（38抗性→30%抗性）。後面講的是等級、數量、價格就不要動。
- 英文常被聽成中文字：魔→more、批／皮→P、低→D。中英夾雜的句子先唸出聲音再想英文。
- 遇到不成詞的字：先唸出來，想台灣玩家會講的同音或近音詞（遊戲名詞、詞綴、孔位、瓦（瓦爾寶珠）、上詞綴、快照、配裝等），再用前後五句確認。聲音對不上的不要硬換成另一個詞。
- 不要為了湊成遊戲名詞而改掉聽起來合理的口語，也不要把比較少見但真有其物的名稱改成常見的。
- 人名、譯名、網友 ID 沒把握就放 doubt，不要自己猜一個。
- 他／它、的／地／得、啦／啊、做法／作法 一律不動。
- 每一句不通順的句子都要交代：要嘛在 fix，要嘛在 doubt，不可以略過不提。"""

ASK_RULES = F.ASK_SYSTEM.replace("你的工作：", """先讀完整支字幕，弄懂影片在講什麼、反覆出現哪些技能、裝備、人名，再從第一句逐句檢查到最後一句。

你的工作：""", 1).replace("不要挑的：", """- 〔另一次聽到：…〕是另一個辨識模型聽同一段聲音的結果。兩邊用字不一樣，而且換過去也通、意思不同的要挑，把另一次的寫法放進 options；另一次明顯亂聽、只差語氣詞的不用挑。
- 單看通順，但換成一個同音或近音的字更合理、更像他會講的話（例：會買→回賣、有用→要用）。
不要挑的：""", 1)


def _waiting(stop, t0, progress):
    """Claude 看完才會一次回答，中間每 10 秒報一次時間，才不會看起來像當掉。"""
    while not stop.wait(10):
        progress(f"Claude 校對中，已經 {time.time() - t0:.0f} 秒")


def enabled():
    try:
        return bool(json.loads((BASE / "使用者設定.json").read_text(encoding="utf-8-sig")).get("ai_claude"))
    except (OSError, ValueError, AttributeError):
        return False


def find_exe():
    home = Path.home() / ".local" / "bin"
    for p in (shutil.which("claude"), home / "claude.exe", home / "claude"):
        if p and Path(p).is_file():
            return str(p)
    return None


def ask(prompt, model="opus", rules_text=RULES):
    """回傳 Claude 的回答；有問題就丟 RuntimeError（訊息可以直接給使用者看）。"""
    exe = find_exe()
    if not exe:
        raise RuntimeError("找不到 Claude Code")
    # 環境裡有 API 金鑰時 Claude Code 會優先用它（另外計費），所以拿掉
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC"))}
    with tempfile.TemporaryDirectory() as t:
        rules = Path(t) / "rules.md"
        rules.write_text(rules_text, encoding="utf-8")
        try:
            r = subprocess.run([exe, "-p", "--model", model, "--tools", "", "--setting-sources", "", "--no-session-persistence",
                                "--system-prompt-file", str(rules), "--output-format", "json"],
                               input=prompt.encode("utf-8"), capture_output=True, cwd=t, env=env, timeout=TIMEOUT,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise RuntimeError("Claude 太久沒有回應")
        except OSError as e:
            raise RuntimeError(f"Claude 無法執行：{e}")
    try:
        d = json.loads(r.stdout.decode("utf-8", "replace"))
        text = str(d.get("result") or "")
    except (ValueError, AttributeError):
        raise RuntimeError("Claude 沒有正常回應")
    if d.get("is_error"):
        raise RuntimeError("Claude 沒有完成，可能是沒登入或額度用完：" + text[:120])
    return text


def parse(text):
    m = re.search(r"\{.*\}", text, re.S)
    try:
        d = json.loads(m.group(0))
        fix = [(int(r["id"]) - 1, re.sub(r"\s*〔.*?〕", "", str(r["zh"])).strip(), r.get("sure") is True) for r in d["fix"]]
        doubt = [(int(r["id"]) - 1, [re.sub(r"\s*〔.*?〕", "", str(x)).strip() for x in r.get("options") or [] if x],
                  str(r.get("why") or "").strip()) for r in d.get("doubt") or []]
    except (AttributeError, ValueError, KeyError, TypeError):
        raise RuntimeError("Claude 的回答格式不對")
    return fix, doubt


def _parts(cues):
    idx = [i for i, c in enumerate(cues) if c["text"].strip()]
    return [idx[k:k + PART] for k in range(0, len(idx), PART)]


def _builder(cues, vocab, script_lines, title, topics, hints, low_conf, past, heard):
    """回傳「第幾句們 → 要給 Claude 看的內容」。"""
    hints, heard = hints or {}, heard or {}
    terms = F.Terms(vocab)
    sounds = F.SoundIndex(terms.core | {t for t, pri in terms.terms.items() if pri >= 2} | set(topics))
    script = "\n".join(script_lines or ())

    def build(part):
        near, rows = {}, []
        for k in range(0, len(part), F.BATCH):
            near.update(dict.fromkeys(terms.pick("".join(cues[i]["text"] for i in part[k:k + F.BATCH]), 120)))
        for i in part:
            flat = F._norm(cues[i]["text"])
            hs = [h for h in hints.get(i, []) if h[0].lower() in flat.lower()]
            hs += [h for h in sounds.find(flat, topics) if h not in hs]
            rows.append(f"{i + 1}\t{cues[i]['text']}"
                        + F._mark(hs[:4], cues[i].get("conf", 1.0) < low_conf, [x for x in past if x[0] in flat])
                        + (f"〔另一次聽到：{heard[i]}〕" if i in heard else ""))
        head = [("影片名稱", title), ("本片名詞", "、".join(topics)), ("惡魔貓常用的遊戲用語", "、".join(sorted(terms.core))),
                ("讀音或字形接近的遊戲術語", "、".join(near)),
                ("他以前在別的影片改過的錯字（看文意，不是每次都要改）", "、".join(f"{a}→{b}" for a, b in past[:F.PAST])),
                ("講稿", script if len(script) <= 12000 else ""),
                ("字幕（句號<TAB>內容<TAB>提示）", "\n".join(rows))]
        return "\n\n".join(f"{a}：\n{b}" for a, b in head if b)
    return build


def review(cues, vocab, script_lines=None, title="", topics=(), hints=None, low_conf=0.0, past=(), progress=print, ask_fn=ask, heard=None):
    """cues 就地修改。成功回傳 (套用清單, 建議清單, 可疑句子)，格式和 poe_proof 相同；失敗回傳 None，cues 不變。"""
    t0 = time.time()
    parts = _parts(cues)
    build = _builder(cues, vocab, script_lines, title, topics, hints, low_conf, past, heard)
    fixes, doubts, stop = [], [], threading.Event()
    progress(f"Claude 校對：一次看完整支 {sum(map(len, parts))} 句，大約要 3～5 分鐘")
    threading.Thread(target=_waiting, args=(stop, t0, progress), daemon=True).start()
    try:
        for n, part in enumerate(parts):
            progress(f"AI 校對進度 {n}/{len(parts)}")
            fix, doubt = parse(ask_fn(build(part)))
            own = set(part)
            fixes += [x for x in fix if x[0] in own]
            doubts += [x for x in doubt if x[0] in own]
    except Exception as e:                                  # noqa: BLE001  不管什麼問題都要能改用原本的 AI
        progress(f"提醒：{e}。")
        return None
    finally:
        stop.set()
    progress(f"AI 校對進度 {len(parts)}/{len(parts)}")
    applied, suggested = [], {}
    for i, new, sure in fixes:
        old = cues[i]["text"]
        if not new or F._norm(new) == F._norm(old):
            continue
        # 和原句差太多的像在改寫，改成問使用者
        if sure and difflib.SequenceMatcher(None, F._norm(old), F._norm(new), autojunk=False).ratio() >= .4:
            cues[i]["text"] = new
            applied.append((cues[i]["start"], old, new, "Claude 校對"))
        else:
            suggested[i] = (cues[i]["start"], old, new, "Claude 沒把握")
    progress(f"Claude 校對完成：自動修正 {len(applied)} 句，建議 {len(suggested)} 句，花了 {time.time() - t0:.0f} 秒")
    return applied, list(suggested.values()), sorted({x[0]: x for x in doubts}.values())


def find_doubts(cues, vocab, title="", topics=(), hints=None, low_conf=0.0, past=(), progress=print, ask_fn=None, heard=None):
    """校對完再看一次，挑出可能還有錯的句子給使用者確認；不改字幕。格式和 poe_proof.find_doubts 相同。"""
    fn = ask_fn or (lambda p: ask(p, rules_text=ASK_RULES))
    build = _builder(cues, vocab, None, title, topics, hints, low_conf, past, heard)
    out, stop = {}, threading.Event()
    progress("Claude 再看一次，挑出可能還有錯的句子")
    threading.Thread(target=_waiting, args=(stop, time.time(), progress), daemon=True).start()
    try:
        for part in _parts(cues):
            got = F.parse_asks(fn(build(part)))
            out.update({i: got[i + 1] for i in part if i + 1 in got})
    except Exception as e:                                  # noqa: BLE001  挑不成就改用原本的 AI 挑
        progress(f"提醒：{e}。")
        return [], False
    finally:
        stop.set()
    return [(i, opts, why) for i, (opts, why) in sorted(out.items())], True
