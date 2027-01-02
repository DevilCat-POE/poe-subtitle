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
main{max-width:900px;margin:0 auto;padding:16px 24px 50vh}
.help{color:var(--dim);font-size:15px;margin:0 0 14px}.help b{color:var(--ink)}
.it{background:var(--panel);border:1px solid var(--edge);border-left-width:4px;padding:14px 16px;margin-bottom:14px}
.it.on{border-color:var(--gold)}.it.done{border-left-color:var(--ok)}
.top{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.top b{color:var(--gold)}.why{color:var(--dim);font-size:14px}.st{margin-left:auto;color:var(--ok);font-size:14px}
button,input{font:inherit;color:inherit}
button{min-height:38px;border:1px solid #5c4a2e;background:#1f1912;padding:5px 14px;cursor:pointer}button:hover{border-color:var(--gold)}button:focus-visible{outline:2px solid var(--goldhi);outline-offset:1px}
button[aria-pressed=true]{background:#3a2a16;border-color:var(--gold);color:var(--goldhi)}button small{color:var(--dim);margin-left:8px}button mark{background:none;color:var(--goldhi);font-weight:700}
.ctx{display:flex;gap:8px;align-items:center;color:var(--dim);font-size:15px;margin:6px 0}.ctx input{flex:1;min-width:0;background:none;border:1px solid transparent;padding:3px 8px}.ctx input:hover{border-color:var(--edge)}.ctx input:focus{border-color:var(--gold);outline:0;color:var(--ink);background:#0a0907}
.main{display:flex;gap:8px}.main input{flex:1;min-width:0;font-size:21px;min-height:50px;padding:6px 12px;background:#0a0907;border:1px solid #5c4a2e}.main input:focus{border-color:var(--goldhi);outline:1px solid var(--goldhi)}
.next{background:linear-gradient(#6a2618,#4b1a12);border-color:var(--gold);color:#f3dfb3;font-weight:700;white-space:nowrap}
.row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}.row>span{color:var(--dim);font-size:14px}.act button{font-size:14px;min-height:34px}.line{color:var(--goldhi);margin-top:8px}
.notes{color:var(--dim);font-size:15px}.notes h2{font-size:16px;color:var(--gold)}
</style></head><body><header><h1>字幕逐項確認</h1><span id="left"></span><span id="msg" role="status"></span></header>
<main><p class="help"><b>大框裡的字就是字幕現在的字，直接改就好，會自動存進 SRT。</b><br>按 Enter 或是「下一題」才會換題，其他動作都停在原地。上一句、下一句也可以點進去改。<span id="f2">F2 聽原音。</span></p><div id="list"></div><div id="notes" class="notes"></div></main>
<script>
// 每一題的畫面只建立一次，之後只更新內容、不重畫，游標和打到一半的字才不會不見
const K=new URLSearchParams(location.search).get("k"),$=i=>document.getElementById(i);let D,cur=0,snd=new Audio(),q=Promise.resolve(),waiting=0;const C=[];
const el=(t,p={},...c)=>{const e=Object.assign(document.createElement(t),p);e.append(...c);return e};
const clock=s=>{s=Math.floor(s);const m=Math.floor(s/60);return(m>59?Math.floor(m/60)+":"+String(m%60).padStart(2,"0"):m)+":"+String(s%60).padStart(2,"0")};
const say=(t,bad)=>{$("msg").textContent=t;$("msg").className=bad?"bad":""},tidy=s=>s.trim().split(/\s+/).join(" ");
async function api(path,body){const r=await fetch(path+"?k="+K,body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{});const j=await r.json();if(!r.ok)throw Error(j.error);return j}
function diff(a,b){let i=0,j=0;while(i<a.length&&i<b.length&&a[i]===b[i])i++;while(j<b.length-i&&j<a.length-i&&a[a.length-1-j]===b[b.length-1-j])j++;const s=el("span");s.append(b.slice(0,i));if(b.length-j>i)s.append(el("mark",{textContent:b.slice(i,b.length-j)}));s.append(b.slice(b.length-j));return s}
function send(p,note){say("儲存中…");waiting++;q=q.then(async()=>{try{const r=await api("/pick",[p]);waiting--;if(!waiting){D=r;refresh()}say(note?note(r):"✓ 已存進 SRT")}catch(x){waiting--;say("沒有存成功："+x.message,true)}})}
// 一個可以改字的框：離開時自動存，空白不存。box.was 是 SRT 裡現在的字
function field(save,leave){const box=el("input",{type:"text",spellcheck:false,autocomplete:"off"});let ended=0;
 box.keep=()=>{const t=tidy(box.value);if(!t){box.value=box.was;return false}if(t===box.was)return false;save(t);return true};
 box.put=t=>{if(document.activeElement===box&&tidy(box.value)!==box.was)return;if(box.value!==t&&tidy(box.value)!==t)box.value=t;box.was=t};   // 正在打字就不動它
 box.onblur=()=>box.keep();box.addEventListener("compositionend",()=>ended=Date.now());
 box.onkeydown=v=>{if(v.isComposing||v.keyCode===229||Date.now()-ended<60)return;                                          // 選字中的 Enter、上下鍵是輸入法的
  if(v.key==="Escape"){box.value=box.was;v.preventDefault()}else if(["Enter","ArrowUp","ArrowDown"].includes(v.key)){v.preventDefault();leave(v.key)}};
 return box}
function build(it,n){
 const c={},pick=(text,more,note)=>send({id:it.id,text,...more},note),I=()=>D.items[n];
 c.box=field(t=>{c.box.was=t;pick(t)},k=>k==="Enter"?c.ok():go(n+(k==="ArrowUp"?-1:1)));c.box.setAttribute("aria-label","這一句的字幕");
 c.ok=()=>{if(!c.box.keep()&&!I().done){I().done=true;pick(I().now??"")}next(n)};
 c.set=t=>{c.box.value=t;c.box.was=t;pick(t);c.box.focus()};
 const ctx=(name,at)=>{const b=field(t=>{b.was=t;send({at:I()[at],text:t})},()=>c.box.focus()),w=el("label",{className:"ctx"},name,b);b.row=w;return b};
 c.pre=ctx("上一句","before_at");c.post=ctx("下一句","after_at");
 c.st=el("span",{className:"st"});
 c.ops=it.options.filter(o=>o.text).map(o=>{const b=el("button",{onclick:()=>c.set(o.text)},diff(it.text,o.text),el("small",{textContent:o.text===it.text?"原句":o.note}));b.o=o;return b});
 c.all=it.options.filter(o=>o.others).map(o=>{const b=el("button",{textContent:`其他 ${o.others} 句的「${o.word[0]}」也改成「${o.word[1]}」`,onclick:()=>{b.used=true;pick(o.text,{all:true},r=>`✓ 已存進 SRT，改了 ${r.changed} 句`)}});b.o=o;return b});
 c.same=el("button",{onclick:()=>pick(I().now,{same:true},r=>`✓ 已存進 SRT，改了 ${r.changed} 句`)});
 const join=(side,on)=>{const t=tidy(c.box.value)||I().now;c.box.was=t;pick(t,{[side]:on},()=>on?"✓ 接好了，已存進 SRT":"✓ 拆開了，已存進 SRT")};   // 打到一半的字也一起接
 c.jp=el("button",{onclick:()=>join("prev",!I().prev)});c.jn=el("button",{onclick:()=>join("next",!I().next)});
 c.del=el("button",{onclick:()=>{if(I().now===null)c.set(it.text);else{c.box.value=c.box.was="";pick("")}}});
 c.line=el("div",{className:"line"});
 const top=el("div",{className:"top"},el("b",{textContent:`${n+1}.　${clock(it.start)}`}),el("span",{className:"why",textContent:it.why.join("；")}));
 if(D.media)top.append(el("button",{textContent:"▶ 聽原音",onclick:()=>play(n)}));top.append(c.st);
 c.e=el("div",{className:"it"},top,c.pre.row,el("div",{className:"main"},c.box,el("button",{className:"next",textContent:"下一題 ↵",onclick:()=>c.ok()})),c.post.row,
  el("div",{className:"row",hidden:c.ops.length<2},el("span",{textContent:"換成"}),...c.ops,...c.all),el("div",{className:"row act"},c.same,c.jp,c.jn,c.del),c.line);
 for(const t of["focusin","click"])c.e.addEventListener(t,()=>mark(n),true);return c}   // 先標記再做按鈕的事，按「下一題」才不會又標回來
function refresh(){D.items.forEach((it,n)=>{const c=C[n],gone=it.now===null;c.e.classList.toggle("done",it.done);c.st.textContent=gone?"已刪掉":it.done?"✓ 已確認":"";
  c.box.put(it.now??"");c.box.placeholder=gone?"這句已經刪掉，打字就會加回來":"空白不會存；要刪掉請按「刪掉這句」";
  for(const[b,t]of[[c.pre,it.before],[c.post,it.after]]){b.row.hidden=t===null;b.put(t??"")}
  c.ops.forEach(b=>b.setAttribute("aria-pressed",b.o.text===it.now));c.all.forEach(b=>b.hidden=b.used||b.o.text!==it.now);
  c.same.hidden=!it.same||c.all.some(b=>!b.hidden);if(it.same)c.same.textContent=`還有 ${it.same[2]} 句也是「${it.same[0]}」，一起改成「${it.same[1]}」`;
  c.jp.hidden=gone||it.before===null;c.jn.hidden=gone||it.after===null;c.jp.textContent=it.prev?"✓ 已接回上一句（按一下拆開）":"↑ 接回上一句";c.jn.textContent=it.next?"✓ 已接到下一句（按一下拆開）":"↓ 接到下一句";c.jp.setAttribute("aria-pressed",it.prev);c.jn.setAttribute("aria-pressed",it.next);
  c.del.textContent=gone?"救回這句":"刪掉這句";c.line.hidden=!it.line;c.line.textContent="接好的句子："+it.line});count()}
function count(){const L=D.items.filter(i=>!i.done).length;$("left").textContent=!D.items.length?"沒有需要確認的地方":L?`還有 ${L} 題，共 ${D.items.length} 題`:`${D.items.length} 題都確認完了，可以關掉視窗`}
function mark(n){cur=n;C.forEach((c,i)=>c.e.classList.toggle("on",i===n))}
function go(n){if(!C[n])return;mark(n);const b=C[n].box;b.focus({preventScroll:true});b.setSelectionRange(b.value.length,b.value.length);C[n].e.scrollIntoView({block:"center"})}
function next(n){count();const k=D.items.findIndex((x,i)=>i>n&&!x.done),m=k<0?D.items.findIndex(x=>!x.done):k;if(m>=0)go(m)}
function play(n){snd.pause();snd=new Audio(`/clip?k=${K}&id=${D.items[n].id}`);snd.play().catch(()=>say("這一段聲音放不出來",true))}
addEventListener("keydown",v=>{if(v.key==="F2"&&D&&D.media&&C[cur]){v.preventDefault();play(cur)}});
addEventListener("pagehide",()=>{const b=document.activeElement,c=C[cur];if(!c)return;const t=tidy(b.value||""),i=D.items[cur],p=b===c.box?{id:i.id}:b===c.pre?{at:i.before_at}:b===c.post?{at:i.after_at}:null;if(p&&t&&t!==b.was)fetch("/pick?k="+K,{method:"POST",keepalive:true,body:JSON.stringify([{...p,text:t}])})});
setInterval(()=>api("/ping").catch(()=>say("程式已經結束，請重新打開這個視窗",true)),30000);
api("/data").then(d=>{D=d;document.title=d.name+"｜逐項確認";$("f2").hidden=!d.media;C.push(...d.items.map(build));$("list").append(...C.map(c=>c.e));
 if(d.notes.length)$("notes").append(el("h2",{textContent:"另外請聽一下（沒有字可以改）"}),...d.notes.map(n=>el("p",{textContent:clock(n.start)+"　"+n.text})));
 refresh();const k=d.items.findIndex(i=>!i.done);if(k>0)go(k);else if(C.length){mark(0);C[0].box.focus({preventScroll:true})}}).catch(x=>say(x.message,true));
</script></body></html>"""


def view(srt, media, data=None):
    """清單加上前後句，給畫面用。"""
    data = data or C.load(srt)
    cues, lines = C.parts(srt, data), ps.parse_srt(srt)
    done = {it["start"] for it in data["items"] if it["done"]}
    for it in data["items"]:
        it["same"] = C.same_word(cues, it, done) if it["done"] and it["now"] != it["text"] else None
        for k, c in (("before", next((c for c in reversed(cues) if c["start"] < it["start"] - .002), None)),
                     ("after", next((c for c in cues if c["start"] > it["start"] + .002), None))):
            it[k], it[k + "_at"] = (c["text"], c["start"]) if c else (None, None)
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
