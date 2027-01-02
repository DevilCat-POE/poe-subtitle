"""在使用者電腦上跑：存下 AI 校對和可疑句子的完整結果（JSON），只存字幕文字，不存金鑰。
python ask_test.py <程式資料夾> <學習包資料夾> <輸出資料夾>"""
import sys, io, json, zipfile, tempfile, contextlib, time
from pathlib import Path
code, packs, out = map(Path, sys.argv[1:4]); out.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(code))
import poe_subtitle as P, poe_archive as A, poe_proof as F
A.archive = lambda *a, **k: None
real = F.proofread
def one(name, words):
    keep = {}
    def spy(cues, vocab, script=None, provider=None, **kw):
        keep['cues0'] = [dict(c) for c in cues]
        r = real(cues, vocab, script, provider, **kw)
        keep['cues1'] = [dict(c) for c in cues]; keep['applied'], keep['suggested'], keep['complete'] = r
        fixed = []
        t = time.time()
        for v in (1, 2):
            keep[f'ask{v}'] = F.find_doubts(cues, vocab, provider, progress=lambda *_: None, title=kw.get('title', ''), topics=kw.get('topics', ()),
                                            hints=kw.get('hints'), low_conf=kw.get('low_conf', 0))
        keep['ask_sec'] = time.time() - t
        return r
    F.proofread = spy
    with tempfile.TemporaryDirectory() as t, contextlib.redirect_stdout(io.StringIO()):
        (Path(t) / f'{name} 原文.json').write_bytes(words)
        P.main([str(Path(t) / f'{name} 原文.json'), '--vocab', str(code / '火炬和流亡詞彙庫.csv'), '--out-dir', t, '--flat', '--no-script', '--ai-proof'])
    (out / f'{name}.json').write_text(json.dumps(keep, ensure_ascii=False), encoding='utf-8')
    print(name, '完成' if keep['complete'] else 'AI 沒看完', len(keep['applied']), len(keep['suggested']), len(keep['ask1']), len(keep['ask2']), round(keep['ask_sec']), '秒', flush=True)
for z in sorted(packs.glob('*學習包.zip')):
    name = z.stem.replace(' 學習包', '')
    if (out / f'{name}.json').exists(): continue
    with zipfile.ZipFile(z) as f: words = f.read('原文.json')
    try: one(name, words)
    except Exception as e: print(name, '失敗', type(e).__name__, e, flush=True)
