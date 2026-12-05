"""Write auto_rate.html, the /testcase-auto-rate page: per release period, how many cases were created and how many of them are automated.

    python db/system_test_db/testcase/auto_rate.py     # auto_rate.html next to this script

The page reads /testcase/data.json when it opens (the newest snapshot with the hand edits on top), so it is always as current as
/testcase and needs no rebuild when a case changes; only a change of this file needs one. A case belongs to the period of its
created_in label ("R140 and earlier", then R141, R142, ...). Rules, also printed on the page:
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
table.t{width:100%;border-collapse:collapse;font-size:14px}
table.t th{font-size:12px;text-transform:uppercase;letter-spacing:.5px;color:var(--muted);text-align:right;padding:6px 10px;border-bottom:1px solid var(--border)}
table.t td{text-align:right;padding:7px 10px;border-bottom:1px solid var(--border);font-variant-numeric:tabular-nums}
table.t th:first-child,table.t td:first-child{text-align:left;font-weight:600}
table.t tr.tot td{font-weight:700;border-top:2px solid var(--border2)}
table.t td.rate{font-size:20px;font-weight:700;color:var(--cyan)}
.note{font-size:13px;color:var(--muted);line-height:1.7}
"""

JS = r"""
const OSLABEL={all:'All OS',win:'Windows',mac:'macOS'};
const S={os:'all'};let DATA=null;
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const relNum=s=>{const m=/R(\d+)/.exec(s||'');return m?+m[1]-(/earlier/i.test(s)?0.5:0):-1};
const pct=(a,b)=>b?(100*a/b).toFixed(1)+'%':'-';
const ONLY_OS={};  // case id -> 'win' or 'mac' for a case that exists on one OS only (empty until such a case is named)
function rows(os){
 const by={};
 for(const c of DATA.cases){
  if(ONLY_OS[c.id]&&ONLY_OS[c.id]!==os)continue;
  if(!Object.values(c.os).some(b=>b.life!=='invalid'))continue;  // every block of the case is invalid: left out of both tables
  const p=c.created_in||'unknown';
  const r=by[p]||(by[p]={p,total:0,auto:0,dev:0,plan:0,invalid:0,allos:0,noblock:0});
  const blocks=c.os[os]?[c.os[os]]:[];
  if(!blocks.length){r.total++;r.plan++;r.noblock++;continue}  // every case counts on both OS: no block for this OS = not automated here
  const live=blocks.filter(b=>b.life!=='invalid');
  if(!live.length){r.invalid++;continue}
  r.total++;
  if(live.some(b=>b.life==='online'))r.auto++;else if(live.some(b=>b.life==='dev'))r.dev++;else r.plan++;
  if(live.every(b=>b.life==='online'))r.allos++;
  const rel=live.filter(b=>b.life==='online'&&b.released).map(b=>b.released).sort((x,y)=>relNum(x)-relNum(y))[0];  // one OS here, so this is that OS's block
  if(rel){const q=by[rel]||(by[rel]={p:rel,total:0,auto:0,dev:0,plan:0,invalid:0,allos:0,done:0});q.done=(q.done||0)+1}
 }
 return Object.values(by).sort((a,b)=>relNum(a.p)-relNum(b.p));
}
function table(os){
 const rs=rows(os);
 const sum=rs.reduce((a,r)=>({t:a.t+r.total,a:a.a+r.auto,d:a.d+(r.done||0),n:a.n+r.noblock}),{t:0,a:0,d:0,n:0});
 const trs=rs.map(r=>`<tr><td>${esc(r.p)}</td><td>${r.total}</td><td>${r.auto}</td><td class="rate">${pct(r.auto,r.total)}</td><td>${r.noblock}</td><td>${r.done||0}</td></tr>`).join('');
 const tot=`<tr class="tot"><td>All releases</td><td>${sum.t}</td><td>${sum.a}</td><td class="rate">${pct(sum.a,sum.t)}</td><td>${sum.n}</td><td>${sum.d}</td></tr>`;
 return `<div class="card"><h2>${OSLABEL[os]}</h2><table class="t"><thead><tr><th>Release</th><th>Cases created</th><th>Automated</th><th>Rate</th><th>No block for this OS</th><th>Automated in this release</th></tr></thead><tbody>${trs}${tot}</tbody></table></div>`;
}
function draw(){
 const nAll=DATA.cases.length,nInv=DATA.cases.filter(c=>!Object.values(c.os).some(b=>b.life!=='invalid')).length;
 document.getElementById('app').innerHTML=`<p class="note">Source: the /testcase page data, built ${esc(DATA.built_at||'')}: ${nAll} cases, ${nInv} fully invalid left out, ${nAll-nInv} counted in each table below.</p>`+table('win')+table('mac')+`
  <p class="note">Windows and macOS are counted apart: every case counts in both tables, because every case is meant for both OS; a case with no block for an OS counts there as not automated (column No block for this OS), and a case is automated on an OS when that OS's block is online (its test is on main). Only a case that is named as one-OS-only is left out of the other table (none so far). A case counts in the release it was created in ("R140 and earlier" holds the cases older than the R141 final report or already in the oldest spec history, whose real date is lost; the date is the first time the case's row was in the spec or its test reached main, whichever is earlier). A case whose block is invalid is left out. The rate is the state now, so an older release's rate rises when its cases get automated later. "Automated in this release" counts the cases whose online block was released in that release.</p>`;
}
fetch('/testcase/data.json',{cache:'no-store'}).then(r=>{if(!r.ok)throw new Error('data.json answered '+r.status);return r.json()})
 .then(d=>{DATA=d;draw()}).catch(e=>{document.getElementById('app').innerHTML='<div class="card">Cannot read the case data: '+esc(e.message)+'</div>'});
"""


def build():
    nav = core.NAV.replace("{links}", '<a href="/testcase">Cases</a>')
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Test case automation rate</title><style>" + core.CSS + EXTRA_CSS + "</style></head><body>" + nav
        + '<div class="page"><h1>Test case automation rate</h1><p class="muted" style="margin:4px 0 16px">For each release: the cases created in it, how many of them are automated, and the rate.</p>'
        + '<div id="app"><div class="card">Loading...</div></div></div><script>' + JS + "</script></body></html>"
    )


def main():
    out = os.path.join(HERE, "auto_rate.html")
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(build())
    print("wrote auto_rate.html;", os.path.getsize(out) // 1024, "KB")


if __name__ == "__main__":
    main()
