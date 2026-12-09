"""Write auto_rate.html, the /testcase-auto-rate page: per release period, how many cases were created and how many of them are automated.

    python db/system_test_db/testcase/auto_rate.py     # auto_rate.html next to this script

The page reads /testcase/data.json when it opens (the newest snapshot with the hand edits on top), so it is always as current as
/testcase and needs no rebuild when a case changes; only a change of this file needs one. A case belongs to the period of its
created_in label (R141, R142, ...). Rules, also printed on the page:
  automated    = at least one OS block of the case is online (an automated test on main)
  in progress  = no block online, at least one in development
  spec only    = the rest
  invalid      = every block is marked invalid; counted apart and left out of the rate
With an OS chosen, only the blocks of that OS count and a case with no block of that OS is not counted.
"""

import os

import core

HERE = os.path.dirname(os.path.abspath(__file__))

EXTRA_CSS = """
table.t{width:100%;border-collapse:collapse;font-size:14px;table-layout:fixed}
table.t th{font-size:12px;text-transform:uppercase;letter-spacing:.5px;color:var(--muted);text-align:right;padding:6px 12px;border-bottom:1px solid var(--border);vertical-align:bottom}
table.t td{text-align:right;padding:7px 12px;border-bottom:1px solid var(--border);font-variant-numeric:tabular-nums;vertical-align:middle}
table.t th:first-child,table.t td:first-child{text-align:left;font-weight:600;width:14%}
table.t tr.tot td{font-weight:700;border-top:2px solid var(--border2);border-bottom:none}
table.t td.rate .pc{display:block;font-size:20px;font-weight:700;line-height:1.2;color:var(--cyan)}
table.t td.rate .fr{display:block;font-size:12px;color:var(--muted);line-height:1.4}
table.t tr.last td.rate .pc{color:#facc15}
table.t tr.tot td.rate .pc{color:#facc15}
.note{font-size:13px;color:var(--muted);line-height:1.7;margin-top:12px}
"""

JS = r"""
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const pct=(a,b)=>b?(100*a/b).toFixed(1)+'%':'-';
function draw(DATA){
 const cs=document.getElementById('catsum');if(cs)cs.textContent=DATA.summary_text||'';
 const num=s=>+((/R(\d+)/.exec(s||'')||[])[1]||0);
 const by={};
 const row=n=>by[n]||(by[n]={n,created:0,win:0,mac:0});
 for(const c of DATA.cases){
  if(!Object.values(c.os).some(b=>b.life!=='invalid'))continue;  // every block invalid: not a case
  row(num(c.created_in)).created++;
  for(const o of ['win','mac']){const b=c.os[o];
   if(b&&b.life==='online')row(num(b.released||c.created_in))[o]++;}  // automated in the release its test reached main
 }
 const top=Math.max(...Object.keys(by).map(Number));
 const rate=(a,b)=>`<td class="rate"><span class="pc">${pct(a,b)}</span><span class="fr">${a} / ${b}</span></td>`;
 let cc=0,cw=0,cm=0,trs='';
 for(let n=Math.min(...Object.keys(by).map(Number));n<=top;n++){
  const r=by[n]||{n,created:0,win:0,mac:0};
  cc+=r.created;cw+=r.win;cm+=r.mac;
  trs+=`<tr${n===top?' class="last"':''}><td>R${n}</td><td>${r.created}</td><td>${r.win}</td><td>${r.mac}</td>${rate(cw,cc)}${rate(cm,cc)}</tr>`;
 }
 const tot=`<tr class="tot"><td>Total</td><td>${cc}</td><td>${cw}</td><td>${cm}</td>${rate(cw,cc)}${rate(cm,cc)}</tr>`;
 const skipped=DATA.cases.length-cc;
 const head='<tr><th>Release</th><th>Created</th><th>Automated<br>Windows</th><th>Automated<br>macOS</th><th>Cumulative rate<br>Windows</th><th>Cumulative rate<br>macOS</th></tr>';
 const note=`<p class="note">Cumulative rate = automated up to and including that release / cases created up to and including that release; the last row and the Total row are the same sums (yellow). Created counts a case in the release it was created in; Automated counts a case in the release its test reached main, so one row can show more automated than created. ${skipped} of ${DATA.cases.length} cases are left out (every block invalid).</p>`;
 document.getElementById('app').innerHTML=`<div class="card"><table class="t"><thead>${head}</thead><tbody>${trs}${tot}</tbody></table>${note}</div>`;
}
fetch('/testcase/data.json',{cache:'no-store'}).then(r=>{if(!r.ok)throw new Error('data.json answered '+r.status);return r.json()})
 .then(draw).catch(e=>{document.getElementById('app').innerHTML='<div class="card">Cannot read the case data: '+esc(e.message)+'</div>'});
"""


def build():
    nav = core.NAV.replace("{links}", '<a href="/testcase">Cases</a>')
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Test case automation rate</title><style>" + core.CSS + EXTRA_CSS + "</style></head><body>" + nav
        + '<div class="page"><h1>Test case automation rate</h1><p class="muted" id="catsum" style="margin-bottom:10px"></p>'
        + '<div id="app"><div class="card">Loading...</div></div></div><script>' + JS + "</script></body></html>"
    )


def main():
    out = os.path.join(HERE, "auto_rate.html")
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(build())
    print("wrote auto_rate.html;", os.path.getsize(out) // 1024, "KB")


if __name__ == "__main__":
    main()
