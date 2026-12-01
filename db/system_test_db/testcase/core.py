"""Shared pieces of the /testcase prototypes: the report's look (same variables, fonts, top bar, cards) and the data logic.

The page is 10 percent wider than the report (1760px against 1600px) because a case row carries many columns.
"""

CSS = """
:root{--bg:#05081a;--bg2:#0a1628;--card:#111827;--card2:#1a2235;--border:rgba(255,255,255,.08);--border2:rgba(0,199,230,.2);
--fg:#f0f4ff;--muted:#94a3b8;--accent:#0052cc;--cyan:#00c7e6;--grad:linear-gradient(135deg,#0052cc 0%,#00c7e6 100%);
--pass:#10b981;--fail:#ef4444;--warn:#f59e0b;--pass-bg:rgba(16,185,129,.12);--warn-bg:rgba(245,158,11,.12);
--plan:#94a3b8;--plan-bg:rgba(148,163,184,.12);--radius:12px;--radius-sm:6px;--shadow:0 4px 24px rgba(0,0,0,.4)}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Inter','Helvetica Neue',sans-serif;background:var(--bg);color:var(--fg);font-size:15px;line-height:1.55}
.topbar{background:rgba(5,8,26,.95);backdrop-filter:blur(12px);border-bottom:1px solid var(--border);padding:0 32px;height:56px;
display:flex;align-items:center;gap:12px;position:sticky;top:0;z-index:100}
.topbar .logo{font-size:17px;font-weight:700;background:var(--grad);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.topbar .tag{font-size:13px;padding:2px 10px;border-radius:999px;background:rgba(0,199,230,.1);border:1px solid var(--border2);color:var(--cyan);font-weight:600}
.topbar .nav a{font-size:13px;padding:3px 11px;border-radius:999px;border:1px solid var(--border);color:var(--muted);text-decoration:none;font-weight:600;margin-left:6px}
.topbar .nav a:hover,.topbar .nav a.on{color:var(--cyan);border-color:var(--border2);background:rgba(0,199,230,.08)}
.page{max-width:1760px;margin:0 auto;padding:24px 28px 48px}
.card{background:var(--card);border:1px solid var(--border);border-radius:var(--radius);padding:18px 22px;margin-bottom:18px;box-shadow:var(--shadow)}
h1{font-size:26px;font-weight:700}
h2{font-size:15px;font-weight:600;text-transform:uppercase;letter-spacing:.8px;color:var(--cyan);margin-bottom:12px;padding-bottom:8px;border-bottom:1px solid var(--border)}
.muted{color:var(--muted)}.mono{font-family:'JetBrains Mono',Consolas,monospace}
.bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.bar input[type=search],.bar select{background:var(--card2);color:var(--fg);border:1px solid var(--border);border-radius:var(--radius-sm);padding:7px 11px;font-size:14px}
.bar input[type=search]{min-width:280px}
.grp{display:flex;gap:6px;align-items:center;padding-right:10px;margin-right:4px;border-right:1px solid var(--border)}
.grp:last-child{border-right:0}.grp .lbl{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.6px}
.chip{font-size:13px;padding:4px 12px;border-radius:999px;border:1px solid var(--border);background:transparent;color:var(--muted);cursor:pointer;font-weight:600}
.chip:hover{color:var(--cyan);border-color:var(--border2)}.chip.on{color:#fff;background:var(--grad);border-color:transparent}
.chip .n{opacity:.7;margin-left:5px;font-weight:500}
.badge{display:inline-block;font-size:12px;padding:1px 9px;border-radius:999px;font-weight:600;border:1px solid;white-space:nowrap}
.b-online{color:var(--pass);background:var(--pass-bg);border-color:rgba(16,185,129,.3)}
.b-dev{color:var(--warn);background:var(--warn-bg);border-color:rgba(245,158,11,.3)}
.b-plan{color:var(--plan);background:var(--plan-bg);border-color:rgba(148,163,184,.3)}
.b-none{color:#475569;border-color:rgba(71,85,105,.4);border-style:dashed}
.os{font-size:11px;font-weight:700;letter-spacing:.5px;padding:0 7px;border-radius:4px;background:var(--card2);color:var(--cyan);border:1px solid var(--border2)}
.idc{font-family:'JetBrains Mono',Consolas,monospace;font-weight:600;color:var(--cyan);white-space:nowrap}
.kv{display:grid;grid-template-columns:150px 1fr;gap:4px 14px;font-size:14px}.kv dt{color:var(--muted)}.kv dd{white-space:pre-wrap;margin:0}
.count{color:var(--muted);font-size:13px;margin-left:auto}
dialog{background:#20243c;color:var(--fg);border:1px solid var(--border);border-left:4px solid #a78bfa;border-radius:0 10px 10px 0;padding:18px 22px;width:min(720px,94vw);box-shadow:0 12px 32px rgba(0,0,0,.55)}
dialog::backdrop{background:rgba(0,0,0,.5)}dialog pre{background:var(--bg2);padding:10px 12px;border-radius:6px;font-size:13px;overflow:auto;margin:8px 0}
"""

NAV = ('<div class="topbar"><span class="logo">SystemTest</span><span class="tag">Test cases</span>'
       '<span class="nav"><a href="/testcase">Prototypes</a>{links}<a href="#" onclick="apiDlg();return false">API</a></span></div>')

# data + filter logic; every prototype calls init(render) and gets visible() back
JS = r"""
const OSES=DATA.oses,CASES=DATA.cases,OSNAME={win:'Windows',mac:'macOS'};
const LIFE={online:'Online',dev:'Development',plan:'Plan'};
const COLS=['Test Item','Category','Status','Execution Steps','Pass Criteria','Failure Impact','IMF/Escalation Correlation','Source','Owner'];
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const st=(c,o)=>c.os[o]&&c.os[o].Status||'';
const isSpecOnly=c=>Object.values(c.os).every(b=>/^spec-only/i.test(b.Status));
const FILTERS={family:{All:()=>true,IPC:c=>c.family==='IPC'||/IPC/.test(c.category),Stress:c=>c.family==='STRESS'},
 state:{All:()=>true,Done:c=>Object.values(c.os).some(b=>b.life==='online'),'Spec only':isSpecOnly}};
const S={q:'',family:'All',state:'All',os:'all',life:'all'};
function visible(){const q=S.q.toLowerCase();return CASES.filter(c=>{
 if(!FILTERS.family[S.family](c)||!FILTERS.state[S.state](c))return false;
 if(S.os!=='all'&&!c.os[S.os])return false;
 if(S.life!=='all'&&!Object.values(c.os).some(b=>b.life===S.life))return false;
 if(q&&!(c.id+' '+JSON.stringify(c.os)).toLowerCase().includes(q))return false;return true})}
function chips(g){return Object.keys(FILTERS[g]).map(k=>{const n=CASES.filter(FILTERS[g][k]).length;
 return `<button class="chip ${S[g]===k?'on':''}" data-g="${g}" data-k="${k}">${k}<span class="n">${n}</span></button>`}).join('')}
function lifeBadge(b){return b?`<span class="badge b-${b.life}" title="${esc(b.Status)}">${esc(b.Status||'(blank)').slice(0,22)}</span>`:'<span class="badge b-none">no row</span>'}
function osBadges(c){return OSES.filter(o=>c.os[o]).map(o=>`<span class="os">${o.toUpperCase()}</span>`).join(' ')}
function detail(c,o){const b=c.os[o];if(!b)return '<p class="muted">No row for this OS.</p>';
 return '<dl class="kv">'+COLS.map(k=>`<dt>${k}</dt><dd>${esc(b[k])}</dd>`).join('')+'</dl>'}
function controls(){return `<div class="bar"><input type="search" id="q" placeholder="Search id, title, steps, source…">
 <span class="grp"><span class="lbl">Family</span>${chips('family')}</span><span class="grp"><span class="lbl">State</span>${chips('state')}</span>
 <span class="grp"><span class="lbl">OS</span><select id="os"><option value="all">All</option>${OSES.map(o=>`<option value="${o}" ${S.os===o?'selected':''}>${OSNAME[o]||o}</option>`).join('')}</select></span>
 <span class="grp"><span class="lbl">Life</span><select id="life"><option value="all">All</option>${Object.keys(LIFE).map(k=>`<option value="${k}" ${S.life===k?'selected':''}>${LIFE[k]}</option>`).join('')}</select></span>
 <span class="count" id="count"></span></div>`}
function init(render){const root=document.getElementById('ctl');
 const draw=()=>{root.innerHTML=controls();const q=document.getElementById('q');q.value=S.q;
  q.oninput=e=>{S.q=e.target.value;render(visible());count()};
  root.querySelectorAll('.chip').forEach(b=>b.onclick=()=>{S[b.dataset.g]=b.dataset.k;draw()});
  document.getElementById('os').onchange=e=>{S.os=e.target.value;draw()};
  document.getElementById('life').onchange=e=>{S.life=e.target.value;draw()};
  q.focus&&0;count();render(visible())};
 const count=()=>{const n=visible().length;document.getElementById('count').textContent=n+' of '+CASES.length+' cases'};
 draw()}
function apiDlg(){document.getElementById('api').showModal()}
"""

API_DIALOG = """<dialog id="api"><h2>API (planned, not built in this prototype)</h2>
<p class="muted">The page reads and writes the same records the spec workbook holds today; every column is a field.</p>
<pre>GET    /api/testcase                  all cases   (?os=win&amp;family=STRESS&amp;life=online)
GET    /api/testcase/STRESS-01        one case, every OS
POST   /api/testcase                  add    {"id":"IPC-02","os":{"win":{...columns...}}}
PUT    /api/testcase/STRESS-01/win    edit   {"Status":"automated-done","Pass Criteria":"..."}
DELETE /api/testcase/STRESS-01/mac    remove one OS row</pre>
<p class="muted">A new OS is a new key under <span class="mono">os</span>; no page change.</p>
<form method="dialog"><button class="chip on">Close</button></form></dialog>"""
