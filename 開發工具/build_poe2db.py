"""從 POE2DB 匯出的 TSV 產生 poe2db二代術語補充.csv。
用法：
  1. 內建瀏覽器打開 https://poe2db.tw/tw/ ，在 Console 貼上 poe2db_爬蟲.js，會下載 poe2db_YYYYMMDD.tsv
  2. python 開發工具/build_poe2db.py 下載的.tsv
產生：官方新詞（主詞庫沒有的）＋ 簡中譯名轉繁體（玩家常講簡中名字，例：神諭者＝天啟先知＝Oracle）
"""
import sys,urllib.parse
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
TSV=sys.argv[1]
import csv,collections,json,re,time
_d=re.search(r'\d{4}(\d{4})',Path(TSV).name)
TAG=_d.group(1) if _d else time.strftime('%m%d')      # 備註用的重爬日期（取自檔名 poe2db_YYYYMMDD.tsv）
def read_tsv(p):
    for l in open(p,encoding='utf-8-sig'):
        c=l.rstrip('\n').split('\t')
        if len(c)>=4: yield c[:4]
# 保留詞：網站上頁面還在、只是分類頁不再列出的名詞（格式同 TSV）。網站已改名的（同網址、名稱不同）自動略過
data=list(read_tsv(TSV))
now={c[0]:c[1] for c in data}
KEEP_TSV=Path(__file__).resolve().parent/'poe2db_保留詞.tsv'
if KEEP_TSV.exists(): data+=[c+['keep'] for c in read_tsv(KEEP_TSV) if now.get(c[0],c[1])==c[1]]
pairs=[]
for r in csv.DictReader(open(ROOT/'火炬和流亡詞彙庫.csv',encoding='utf-8-sig')):
    if r['繁體中文'] and r['簡體中文']: pairs.append((r['繁體中文'],r['簡體中文']))
for c in data:
    if c[2]: pairs.append((c[1],c[2]))
cnt=collections.defaultdict(collections.Counter)
for t,s in pairs:
    if len(t)!=len(s):continue
    for a,b in zip(t,s):
        if re.match(r'[一-鿿]',a) and re.match(r'[一-鿿]',b): cnt[b][a]+=1

def big5(ch):
    try: ch.encode('big5'); return True
    except: return False
rev=collections.Counter()
for sc,c in cnt.items():
    for a,n in c.items(): rev[a]+=n
m={}
for sc,c in cnt.items():
    if big5(sc): continue   # 繁簡共用字不轉
    best=max(c.items(),key=lambda kv: kv[1]*kv[1]/rev[kv[0]])
    a,n=best
    if big5(a) and n>=2: m[sc]=a
# 對照表是用官方兩版譯名統計出來的，譯法不同時會配錯字（例：产→遺）；配到的不是同一個字就改用 OpenCC
try:
    from opencc import OpenCC
    t2s,s2tw=OpenCC('t2s').convert,OpenCC('s2tw').convert
    for sc in cnt:
        if not big5(sc) and t2s(m.get(sc,''))!=sc and big5(s2tw(sc)): m[sc]=s2tw(sc)
except ImportError: print('提醒：沒有安裝 opencc，簡中譯名可能有錯字（pip install opencc-python-reimplemented）')

m['链']='鍊'     # 本工具一律寫「項鍊」
conv=lambda x:''.join(m.get(ch,ch) for ch in x).replace('防御','防禦')
def big5ok(x):
    try: x.encode('big5'); return True
    except: return False
main=list(csv.DictReader(open(ROOT/'火炬和流亡詞彙庫.csv',encoding='utf-8-sig')))
have_all=set(r['繁體中文'] for r in main)
for f in ['社群與實況主術語補充.csv','使用者誤聽術語補充.csv','poedb術語補充.csv','英文誤聽術語補充.csv','剪映替換表術語補充.csv']:
    have_all|=set(r['繁體中文'] for r in csv.DictReader(open(ROOT/f,encoding='utf-8-sig')))
poe2_tw=set(r['繁體中文'] for r in main if r['遊戲']=='流亡黯道2')
DROP={'Runes_of_Aldur_league','Hideout','Liquid_Emotions','Archnemesis','The_Trial_of_Chaos','Rogue_Exile'}
# 不收：會造成誤替換的詞（用舊影片原文測出來的）
#   雨技能：「賦予技能」的「予技能」會被改成「雨技能」；野獸大師：會擋住「野獸大師艾哈→野獸大師埃哈」
SKIP={'雨技能','野獸大師'}
rows=[];seen=set();tw2en={}
def en_of(slug):
    s=urllib.parse.unquote(slug).replace('_',' ')
    return '' if re.search(r'[一-鿿]',s) else re.sub(r' (I|II|III|IV|V)$','',s)
def add(tw,cn,en,cat,slug):
    tw=tw.strip(); cn=cn.strip()
    if not(2<=len(tw)<=14) or re.search(r'[：:]|^(第 \d|版本|更新)',tw) or not re.search(r'[一-鿿]',tw): return
    if tw in seen or tw in SKIP: return
    seen.add(tw); tw2en.setdefault(tw,en)
    if tw in poe2_tw: return
    rows.append(dict(遊戲='流亡黯道2',類型='官方詞條',分類=cat,繁體中文=tw,簡體中文=cn,英文=en,誤聽寫法='',自動替換='',來源='https://poe2db.tw/tw/'+slug,備註=TAG+' POE2DB 重爬'))
for c in data:
    slug,tw,cn,cat=c[:4]
    if cat in DROP or re.search(r'寵物|裝飾物|藏身處|[{}]|^測試|DNT',tw): continue
    if cat=='Monster' and '．' not in tw and len(c)<5: continue
    tw=re.sub(r' (I|II|III|IV|V|VI)$','',tw); cn=re.sub(r' (I|II|III|IV|V|VI)$','',cn)
    en=en_of(slug)
    p,q=tw.split(' '),cn.split(' ')
    if len(p)==2 and all(re.search(r'[一-鿿]',x) for x in p):
        add(p[0],q[0] if len(q)==2 else '',en,cat,slug)
        add(p[1],q[1] if len(q)==2 else '','', 'BaseType',slug)
    else: add(tw,cn,en,cat,slug)
# 簡中譯名 → 繁體寫法（玩家常講的簡中名字），當斷句保護＋翻譯術語
alias=[]
tradc=set(ch for t in seen|poe2_tw|have_all for ch in t)
KEEP=('Skill_Gems','Support_Gems','Spirit_Gems','Lineage_Supports','Ascendancy_class','Keystone','Notable','Unique_item','Stackable_Currency','Omen','Augment','NPCs','Act','Interlude','Keywords','Essence','Monster','Abyss','Breach','Ritual','Delirium','Expedition','Waystones','EndGame','Charms','Jewels','Talismans','Amulets','Rings','Belts','Quest')
tw_names=seen|poe2_tw
src=[(r['繁體中文'],r['簡體中文'],r['英文']) for r in main+rows if r['遊戲']=='流亡黯道2' and r['分類'].startswith(KEEP)]
aseen=set()
for tw,cn,en in src:
    if not cn or ' ' in cn: continue
    a=conv(cn)
    if a in SKIP or a==tw or len(a)<3 or a in aseen or a in have_all or a in tw_names or not big5ok(a): continue
    if any(ch not in tradc for ch in a): continue
    aseen.add(a)
    alias.append(dict(遊戲='流亡黯道2',類型='人工詞彙',分類='簡中譯名',繁體中文=a,簡體中文=cn,英文=en,誤聽寫法='',自動替換='',來源=TAG+' POE2DB 簡中名稱',備註=f'簡中譯名，官方繁中：{tw}'))
F=['遊戲','類型','分類','繁體中文','簡體中文','英文','誤聽寫法','自動替換','來源','備註']
with open(ROOT/'poe2db二代術語補充.csv','w',encoding='utf-8-sig',newline='') as f:
    w=csv.DictWriter(f,F);w.writeheader();w.writerows(rows+alias)
print('官方新詞',len(rows),'簡中譯名',len(alias))
print(collections.Counter(r['分類'] for r in rows).most_common(25))
for r in alias[:0]: pass
