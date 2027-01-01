# -*- coding: utf-8 -*-
"""
逐項確認的視窗：列出沒把握的地方，選一個或是自己打，選了就直接覆蓋 SRT。
  python poe_confirm_web.py "<字幕.srt>" [影片檔]
只在自己的電腦上開（127.0.0.1），網址帶一次性的密碼，視窗關掉幾分鐘後自己結束。
"""
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import poe_confirm as C
import poe_subtitle as ps

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
IDLE = 300

PAGE = r"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8"><title>字幕逐項確認</title><link rel="icon" href="data:,"><style>
:root{color-scheme:dark;--panel:#14110d;--edge:#3d3020;--gold:#c9a96b;--goldhi:#f0d595;--golddim:#6b5636;--ink:#d9cfbf;--dim:#a39681;--ok:#8fae66}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:#0c0a08;color:var(--ink);font:16px/1.55 "Microsoft JhengHei UI","Microsoft JhengHei","Noto Sans TC",sans-serif}
header{position:sticky;top:0;z-index:1;background:#0c0a08;border-bottom:1px solid var(--golddim);padding:12px 24px;display:flex;flex-wrap:wrap;gap:6px 18px;align-items:center}
h1{margin:0;font-size:20px;color:var(--gold)}#left{color:var(--goldhi);font-weight:700}#msg{margin-left:auto;color:var(--ok)}#msg.bad{color:#eda26a}
main{max-width:900px;margin:0 auto;padding:16px 24px 60px}
.help{color:var(--dim);font-size:14px;margin:0 0 14px}
.it{background:var(--panel);border:1px solid var(--edge);padding:14px 16px;margin-bottom:12px;scroll-margin:120px 0 40vh}
.it.on{border-color:var(--gold)}.it.done:not(.on){opacity:.62}
.top{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}.top b{color:var(--gold)}.why{color:var(--dim);font-size:14px}.st{margin-left:auto;color:var(--ok);font-size:14px}
.ctx{color:var(--dim);font-size:14px;margin:8px 0}
button,input[type=text]{font:inherit;color:inherit;min-height:42px;border:1px solid #5c4a2e;background:#1f1912;padding:6px 14px}
button{cursor:pointer}button:hover{border-color:var(--gold)}button:focus-visible,input:focus-visible{outline:2px solid var(--goldhi);outline-offset:1px}
.op{display:flex;width:100%;gap:12px;align-items:center;text-align:left;margin-top:6px}.op kbd{font:inherit;color:var(--golddim)}.op span{flex:1;font-size:18px}.op mark{background:none;color:var(--goldhi);font-weight:700}.op small{color:var(--dim)}
.op[aria-pressed=true]{background:#3a2a16;border-color:var(--gold)}
.ed{display:flex;gap:12px;align-items:center;margin-top:6px;padding-left:14px;border:1px solid var(--goldhi);background:#3a2a16}.ed kbd{font:inherit;color:var(--golddim)}.ed input[type=text]{flex:1;min-width:0;font-size:18px;border:0;background:none;padding:6px 0;outline:0}.ed button{border-width:0 0 0 1px}
.own{display:flex;gap:8px;margin-top:6px}.own input{flex:1;font-size:18px;min-width:0}.own input.picked{background:#3a2a16;border-color:var(--gold)}
.join{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:8px}.join button{font-size:14px;min-height:36px}.join button[aria-pressed=true]{background:#3a2a16;border-color:var(--gold);color:var(--goldhi)}.join span{color:var(--goldhi)}
label.all{display:flex;gap:8px;align-items:center;margin-top:8px;font-size:14px}label.all input{width:18px;height:18px;accent-color:var(--gold)}
.notes{color:var(--dim);font-size:15px}.notes h2{font-size:16px;color:var(--gold)}
</style></head><body><header><h1>字幕逐項確認</h1><span id="left"></span><span id="msg" role="status"></span></header>
<main><p class="help">點一句就選它，並且直接存進 SRT；要改字就在那一句上接著打，按 Enter 存好換下一題。快速鍵：1、2、3 選擇，↑↓ 換題，空白鍵聽原音。</p><div id="list"></div><div id="notes" class="notes"></div></main>
<script>
const K=new URLSearchParams(location.search).get("k"),$=i=>document.getElementById(i);let D,cur=0,snd=new Audio(),q=Promise.resolve();
const el=(t,p={},...c)=>{const e=Object.assign(document.createElement(t),p);e.append(...c);return e};
const clock=s=>{s=Math.floor(s);const m=Math.floor(s/60);return(m>59?Math.floor(m/60)+":"+String(m%60).padStart(2,"0"):m)+":"+String(s%60).padStart(2,"0")};
const say=(t,bad)=>{$("msg").textContent=t;$("msg").className=bad?"bad":""};
async function api(path,body){const r=await fetch(path+"?k="+K,body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{});const j=await r.json();if(!r.ok)throw Error(j.error);return j}
function diff(a,b){let i=0,j=0;while(i<a.length&&i<b.length&&a[i]===b[i])i++;while(j<b.length-i&&j<a.length-i&&a[a.length-1-j]===b[b.length-1-j])j++;const s=el("span");s.append(b.slice(0,i));if(b.length-j>i)s.append(el("mark",{textContent:b.slice(i,b.length-j)}));s.append(b.slice(b.length-j));return s}
const typed={},alls={},late={};let E=null;                       // E：正在原地改的那一句 {n,k,input}
function caret(ev,box){if(!ev.clientX||!document.caretRangeFromPoint)return null;const c=document.caretRangeFromPoint(ev.clientX,ev.clientY);if(!c||!box.contains(c.startContainer))return null;const p=document.createRange();p.selectNodeContents(box);p.setEnd(c.startContainer,c.startOffset);return p.toString().length}
function edit(n,k,ev,row){
 const it=D.items[n],o=it.options[k],at=caret(ev,row.querySelector("span")),old=E,box=el("input",{type:"text",value:o.text}),me={n,k,input:box,saved:o.text};box.setAttribute("aria-label","改這一句");
 const next=()=>{E=null;if(box.value.trim()&&box.value!==me.saved)pick(n,box.value);else{redraw(n);after(n)}};
 box.onkeydown=v=>{if(v.isComposing||v.keyCode===229)return;if(v.key==="Enter"){v.preventDefault();next()}else if(v.key==="Escape"){box.value=me.saved;E=null;redraw(n)}};
 box.onblur=()=>{if(E!==me)return;const t=box.value;late[n]=setTimeout(()=>{delete late[n];if(document.activeElement===box)return;if(E===me)E=null;if(t.trim()&&t!==me.saved)pick(n,t,true);else redraw(n)},250)};   // 點到別的地方也會存；等一下再存，才不會吃掉那一下點擊
 E=me;if(old&&old.n!==n&&!late[old.n])redraw(old.n);
 redraw(n,true);const now=document.querySelectorAll(".it")[n].querySelectorAll(".op")[k];
 now.replaceWith(el("div",{className:"ed"},el("kbd",{textContent:k+1}),box,el("button",{textContent:"存好，下一題",onmousedown:v=>v.preventDefault(),onclick:next})));
 box.focus();const p=at??o.text.length;box.setSelectionRange(p,p);pick(n,o.text,true)}
function redraw(n,force){if(E&&E.n===n&&!force)return;const e=document.querySelectorAll(".it")[n];if(e)e.replaceWith(card(D.items[n],n))}
function after(n){const nx=D.items.findIndex((x,i)=>i>n&&!x.done);go(nx<0?n:nx)}
function card(it,n){
 const now=it.now===null?"":it.now,hit=it.options.findIndex(o=>o.text===now),e=el("div",{className:"it"+(it.done?" done":"")+(n===cur?" on":"")});e.dataset.n=n;
 e.onfocusin=e.onclick=()=>go(n,false);
 const top=el("div",{className:"top"},el("b",{textContent:clock(it.start)}),el("span",{className:"why",textContent:it.why.join("；")}));
 if(D.media)top.append(el("button",{textContent:"▶ 聽原音",onclick:()=>play(it)}));
 top.append(el("span",{className:"st",textContent:it.done?"✓ 已確認":""}));e.append(top);
 if(it.before)e.append(el("div",{className:"ctx",textContent:"上一句："+it.before}));
 it.options.forEach((o,k)=>{const b=el("button",{className:"op",onclick:v=>o.text?edit(n,k,v,b):pick(n,"")},el("kbd",{textContent:k+1}),o.text?diff(it.text,o.text):el("span",{textContent:"刪掉這句"}));if(o.text)b.append(el("small",{textContent:o.note}));b.setAttribute("aria-pressed",it.done&&hit===k);e.append(b)});
 const own=el("input",{type:"text",placeholder:"都不是？在這裡打整句，按 Enter",value:typed[it.id]??(it.done&&hit<0?now:""),className:it.done&&hit<0?"picked":""});own.setAttribute("aria-label","自己打這一句");
 const send=()=>{if(own.value.trim())pick(n,own.value)};own.oninput=()=>typed[it.id]=own.value;own.onkeydown=v=>{if(v.key==="Enter"&&!v.isComposing&&v.keyCode!==229)send()};
 e.append(el("div",{className:"own"},own,el("button",{textContent:"用這句",onclick:send})));
 const w=it.options.find(o=>o.others);
 if(w){const c=el("input",{type:"checkbox",checked:!!alls[it.id],onchange:()=>alls[it.id]=c.checked});e.append(el("label",{className:"all"},c,`選「${w.word[1]}」時，其他 ${w.others} 句的「${w.word[0]}」也一起改`))}
 if(it.now!==null){const j=el("div",{className:"join"}),b=(side,on,a,z)=>{const x=el("button",{textContent:on?z:a,onclick:()=>join(n,side,!on)});x.setAttribute("aria-pressed",on);j.append(x)};
  if(it.before!==null)b("prev",it.prev,"↑ 接回上一句","✓ 已接回上一句，按一下拆開");if(it.after!==null)b("next",it.next,"↓ 接到下一句","✓ 已接到下一句，按一下拆開");
  if(it.line)j.append(el("span",{textContent:"接好的句子："+it.line}));e.append(j)}
 if(it.after)e.append(el("div",{className:"ctx",textContent:"下一句："+it.after}));
 return e}
function draw(){const L=D.items.filter(i=>!i.done).length;$("left").textContent=!D.items.length?"沒有需要選的地方":L?`還有 ${L} 題，共 ${D.items.length} 題`:`${D.items.length} 題都確認完了`;
 if($("list").children.length!==D.items.length)$("list").replaceChildren(...D.items.map(card));else D.items.forEach((_,n)=>redraw(n));   // 正在改的那一題不重畫，打到一半的字才不會不見
 if(E)document.querySelectorAll(".it")[E.n].querySelector(".st").textContent=D.items[E.n].done?"✓ 已確認":"";
 $("notes").replaceChildren(...(D.notes.length?[el("h2",{textContent:"另外請聽一下（沒有字可以選）"}),...D.notes.map(n=>el("p",{textContent:clock(n.start)+"　"+n.text}))]:[]))}
function go(n,scroll=true){if(n<0||n>=D.items.length)return;cur=n;document.querySelectorAll(".it").forEach((e,i)=>e.classList.toggle("on",i===n));if(scroll)document.querySelectorAll(".it")[n].scrollIntoView({block:"nearest"})}
function join(n,side,on){const it=D.items[n],t=E&&E.n===n?E.input.value:typed[it.id]||"";E=null;pick(n,t.trim()?t:it.now,true,{[side]:on})}   // 打到一半還沒存的字也一起接
function pick(n,text,stay,more){const it=D.items[n];clearTimeout(late[n]);delete late[n];if(E&&E.n===n&&!stay)E=null;q=q.then(async()=>{say("儲存中…");try{const r=await api("/pick",[{id:it.id,text,all:!!alls[it.id],...more}]);D=r;delete typed[it.id];say(more?(Object.values(more)[0]?"接好了，已存進 SRT":"拆開了，已存進 SRT"):r.changed>1?`已存進 SRT，改了 ${r.changed} 句`:"已存進 SRT");draw();if(!stay)after(n)}catch(x){say("沒有存成功："+x.message,true)}})}
function play(it){snd.pause();snd=new Audio(`/clip?k=${K}&id=${it.id}`);snd.play().catch(()=>say("這一段聲音放不出來",true))}
document.onkeydown=v=>{if(v.target.matches("input[type=text]")||v.ctrlKey||v.altKey||v.metaKey||!D)return;const it=D.items[cur];if(!it)return;
 if(/^[1-3]$/.test(v.key)&&it.options[v.key-1])pick(cur,it.options[v.key-1].text);else if(v.key==="ArrowDown")go(cur+1);else if(v.key==="ArrowUp")go(cur-1);else if(v.key===" "&&!v.target.matches("button,input")&&D.media)play(it);else return;v.preventDefault()};
addEventListener("pagehide",()=>{if(E&&E.input.value.trim()&&E.input.value!==E.saved)fetch("/pick?k="+K,{method:"POST",keepalive:true,body:JSON.stringify([{id:D.items[E.n].id,text:E.input.value}])})});
setInterval(()=>api("/ping").catch(()=>say("程式已經結束，請重新打開這個視窗",true)),30000);
api("/data").then(d=>{D=d;document.title=d.name+"｜逐項確認";cur=Math.max(0,d.items.findIndex(i=>!i.done));draw();go(cur)}).catch(x=>say(x.message,true));
</script></body></html>"""


def view(srt, media, data=None):
    """清單加上前後句，給畫面用。"""
    data = data or C.load(srt)
    cues, lines = C.parts(srt, data), ps.parse_srt(srt)
    for it in data["items"]:
        it["before"] = next((c["text"] for c in reversed(cues) if c["start"] < it["start"] - .002), None)
        it["after"] = next((c["text"] for c in cues if c["start"] > it["start"] + .002), None)
        it["line"] = next(c["text"] for c in reversed(lines) if c["start"] < it["start"] + .002) if it["prev"] or it["next"] else ""
    return dict(data, name=Path(srt).stem, media=bool(media))


def clip(media, start, end):
    """切出這一句的聲音，前後各多留 1 秒；轉成 WAV，任何影片格式都放得出來。"""
    a = max(0, start - 1)
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{a:.3f}", "-i", str(media), "-t", f"{end + 1 - a:.3f}",
                        "-vn", "-ac", "1", "-ar", "24000", "-f", "wav", "-"], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=60, creationflags=NOWIN)
    if r.returncode or not r.stdout:
        raise ValueError("切不出聲音")
    return r.stdout


def make_server(srt, media=None):
    """回傳 (server, 網址)。其他工坊可以直接用這個網址開視窗。"""
    key, lock = secrets.token_urlsafe(16), threading.Lock()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, body, kind="application/json", code=200):
            b = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(b))), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def handle_any(self, post):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            n = int(self.headers.get("Content-Length") or 0)
            if not secrets.compare_digest(q.get("k", "").encode(), key.encode()) or n > 1_000_000 \
                    or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                self.close_connection = True
                return self.reply({"error": "不允許"}, code=403)
            self.server.seen = time.time()
            try:
                with lock:
                    if post and u.path == "/pick":
                        return self.reply(view(srt, media, C.apply(srt, json.loads(self.rfile.read(n)))))
                    if not post and u.path == "/data":
                        return self.reply(view(srt, media))
                if not post and u.path == "/":
                    return self.reply(PAGE.encode("utf-8"), "text/html; charset=utf-8")
                if not post and u.path == "/ping":
                    return self.reply({})
                if not post and u.path == "/clip" and media:
                    it = next(x for x in C.load(srt)["items"] if x["id"] == int(q["id"]))
                    return self.reply(clip(media, it["start"], it["end"]), "audio/wav")
                self.reply({"error": "沒有這一頁"}, code=404)
            except ConnectionError:
                self.close_connection = True
            except PermissionError:
                self.reply({"error": "字幕檔正被其他程式使用，請先關掉再試"}, code=500)
            except Exception as e:                          # noqa: BLE001
                self.reply({"error": str(e) or type(e).__name__}, code=500)

        def do_GET(self):
            self.handle_any(False)

        def do_POST(self):
            self.handle_any(True)

    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    s.daemon_threads, s.seen = True, time.time()
    return s, f"http://127.0.0.1:{s.server_port}/?k={key}"


def open_window(url):
    if os.name == "nt":
        for root in map(os.environ.get, ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")):
            for exe in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
                if root and (Path(root) / exe).is_file():
                    return subprocess.Popen([str(Path(root) / exe), f"--app={url}", "--window-size=1000,900"])
    webbrowser.open(url)


def main():
    if len(sys.argv) < 2 or not Path(sys.argv[1]).is_file():
        sys.exit(__doc__)
    srt = Path(sys.argv[1]).resolve()
    media = sys.argv[2] if len(sys.argv) > 2 else C.load(srt).get("media")
    os.environ["PATH"] = str(Path(__file__).resolve().parent) + os.pathsep + os.environ.get("PATH", "")   # ffmpeg.exe 可能放在工具旁邊
    s, url = make_server(srt, media if media and Path(media).is_file() else None)

    def idle():
        while time.time() - s.seen < IDLE:
            time.sleep(20)
        s.shutdown()

    threading.Thread(target=idle, daemon=True).start()
    open_window(url)
    s.serve_forever()


if __name__ == "__main__":
    main()
