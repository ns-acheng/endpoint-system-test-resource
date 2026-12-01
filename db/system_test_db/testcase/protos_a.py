"""Prototype 1 (wide table) and prototype 2 (list + side-by-side detail). Each is (title, one-line idea, body html, js)."""

P1 = ("1 · Wide table", "One row per case, every column visible, one status column per OS; click a row for the full text of both OSes.",
"""<div class="card"><div id="ctl"></div>
<div style="overflow:auto;max-height:calc(100vh - 230px)"><table id="t"><thead></thead><tbody></tbody></table></div></div>
<style>#t{border-collapse:collapse;width:100%;font-size:13px}#t th{position:sticky;top:0;background:var(--card2);color:var(--cyan);text-align:left;
padding:8px 10px;font-size:12px;text-transform:uppercase;letter-spacing:.6px;border-bottom:1px solid var(--border2);white-space:nowrap}
#t td{padding:8px 10px;border-bottom:1px solid var(--border);vertical-align:top}#t tr.row{cursor:pointer}#t tr.row:hover td{background:rgba(0,199,230,.05)}
#t td.clip{max-width:300px}.clamp{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;white-space:pre-line}
#t tr.open td{background:rgba(0,82,204,.08)}#t td.exp{padding:14px 18px}.two{display:grid;grid-template-columns:repeat(var(--n),1fr);gap:24px}
.two h3{font-size:13px;color:var(--cyan);margin-bottom:8px}</style>""",
"""const head=['ID','Test item','Category',...OSES.map(o=>(OSNAME[o]||o)+' status'),'Steps','Pass criteria','Failure impact','Source','Owner'];
document.querySelector('#t thead').innerHTML='<tr>'+head.map(h=>`<th>${h}</th>`).join('')+'</tr>';
const open=new Set();
function render(rows){const first=c=>c.os.win||c.os[Object.keys(c.os)[0]];const tb=document.querySelector('#t tbody');
 tb.innerHTML=rows.map(c=>{const b=first(c);const o=open.has(c.id);
  let h=`<tr class="row ${o?'open':''}" data-id="${c.id}"><td class="idc">${c.id}</td><td>${esc(c.title)}</td><td class="muted">${esc(c.category)}</td>`+
   OSES.map(x=>`<td>${lifeBadge(c.os[x])}</td>`).join('')+
   `<td class="clip"><div class="clamp">${esc(b['Execution Steps'])}</div></td><td class="clip"><div class="clamp">${esc(b['Pass Criteria'])}</div></td>`+
   `<td class="clip"><div class="clamp">${esc(b['Failure Impact'])}</div></td><td class="muted">${esc(b.Source).slice(0,60)}</td><td>${esc(b.Owner)}</td></tr>`;
  if(o)h+=`<tr class="open"><td class="exp" colspan="${head.length}"><div class="two" style="--n:${OSES.length}">`+
   OSES.map(x=>`<div><h3>${OSNAME[x]||x}</h3>${detail(c,x)}</div>`).join('')+'</div></td></tr>';return h}).join('');
 tb.querySelectorAll('tr.row').forEach(r=>r.onclick=()=>{const id=r.dataset.id;open.has(id)?open.delete(id):open.add(id);render(visible())})}
init(render);""")

P2 = ("2 · List and compare", "A compact list on the left; the right side shows Windows and macOS (and any later OS) side by side, field by field.",
"""<div class="card"><div id="ctl"></div><div class="split"><div id="list"></div><div id="det"><p class="muted">Pick a case on the left.</p></div></div></div>
<style>.split{display:grid;grid-template-columns:minmax(380px,34%) 1fr;gap:18px;height:calc(100vh - 250px)}
#list{overflow:auto;border-right:1px solid var(--border);padding-right:8px}#det{overflow:auto}
.li{padding:9px 10px;border-radius:8px;cursor:pointer;display:grid;grid-template-columns:96px 1fr auto;gap:8px;align-items:center;border:1px solid transparent}
.li:hover{background:rgba(0,199,230,.05)}.li.on{background:rgba(0,82,204,.15);border-color:var(--border2)}.li .t{font-size:13px;line-height:1.3}
table.cmp{border-collapse:collapse;width:100%;font-size:13px}table.cmp th{background:var(--card2);color:var(--cyan);text-align:left;padding:8px 10px;
position:sticky;top:0;font-size:12px;text-transform:uppercase}table.cmp td{vertical-align:top;padding:8px 10px;border-bottom:1px solid var(--border);white-space:pre-wrap}
table.cmp td.k{color:var(--muted);width:150px;white-space:nowrap}</style>""",
"""let cur=null;
function showDet(c){cur=c.id;const el=document.getElementById('det');
 el.innerHTML=`<h1 class="idc" style="font-size:22px">${c.id}</h1><p style="margin:2px 0 12px">${esc(c.title)}</p>`+
 `<table class="cmp"><thead><tr><th>Field</th>${OSES.map(o=>`<th>${OSNAME[o]||o}</th>`).join('')}</tr></thead><tbody>`+
 COLS.map(k=>`<tr><td class="k">${k}</td>${OSES.map(o=>`<td>${c.os[o]?esc(c.os[o][k]):'<span class="muted">—</span>'}</td>`).join('')}</tr>`).join('')+'</tbody></table>'}
function render(rows){const l=document.getElementById('list');
 l.innerHTML=rows.map(c=>`<div class="li ${c.id===cur?'on':''}" data-id="${c.id}"><span class="idc">${c.id}</span><span class="t">${esc(c.title)}</span>`+
  `<span>${OSES.map(o=>c.os[o]?`<span class="badge b-${c.os[o].life}" style="margin-left:3px">${o[0].toUpperCase()}</span>`:'').join('')}</span></div>`).join('');
 l.querySelectorAll('.li').forEach(e=>e.onclick=()=>{const c=CASES.find(x=>x.id===e.dataset.id);showDet(c);render(visible())});
 if(!cur&&rows[0]){showDet(rows[0])}}
init(render);""")
