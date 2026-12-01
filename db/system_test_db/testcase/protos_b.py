"""Prototype 3 (lifecycle board with a side drawer) and prototype 4 (family matrix with grouped accordions)."""

P3 = ("3 · Lifecycle board", "Three columns: Plan, Development, Online. A card sits in the column of its furthest OS; click it for a drawer with every column of every OS.",
"""<div class="card"><div id="ctl"></div><div id="board"></div></div>
<aside id="dr"><button class="chip" onclick="document.getElementById('dr').classList.remove('on')">Close</button><div id="drb"></div></aside>
<style>#board{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;align-items:start}
.col{background:var(--bg2);border:1px solid var(--border);border-radius:var(--radius);padding:12px;min-height:200px}
.col h3{font-size:13px;text-transform:uppercase;letter-spacing:.7px;margin-bottom:10px;display:flex;justify-content:space-between}
.col.online h3{color:var(--pass)}.col.dev h3{color:var(--warn)}.col.plan h3{color:var(--plan)}
.cards{max-height:calc(100vh - 330px);overflow:auto;display:grid;gap:8px}
.cd{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:10px 12px;cursor:pointer}.cd:hover{border-color:var(--border2)}
.cd .t{font-size:13px;margin:3px 0 6px}.cd .cat{font-size:12px;color:var(--muted)}.cd .os{margin-right:4px}
#dr{position:fixed;top:56px;right:0;bottom:0;width:min(820px,70vw);background:var(--card);border-left:1px solid var(--border2);padding:18px 22px;overflow:auto;
transform:translateX(100%);transition:transform .2s;z-index:90;box-shadow:-12px 0 32px rgba(0,0,0,.5)}#dr.on{transform:none}
.two{display:grid;grid-template-columns:repeat(var(--n),1fr);gap:22px;margin-top:12px}.two h3{font-size:13px;color:var(--cyan);margin-bottom:8px}</style>""",
"""const rank={plan:0,dev:1,online:2};
const lifeOf=c=>Object.values(c.os).reduce((a,b)=>rank[b.life]>rank[a]?b.life:a,'plan');
function drawer(c){document.getElementById('drb').innerHTML=`<h1 class="idc" style="font-size:22px">${c.id}</h1><p>${esc(c.title)}</p>`+
 `<div class="two" style="--n:${OSES.length}">`+OSES.map(o=>`<div><h3>${OSNAME[o]||o} ${lifeBadge(c.os[o])}</h3>${detail(c,o)}</div>`).join('')+'</div>';
 document.getElementById('dr').classList.add('on')}
function render(rows){const by={plan:[],dev:[],online:[]};rows.forEach(c=>by[lifeOf(c)].push(c));
 document.getElementById('board').innerHTML=['plan','dev','online'].map(k=>`<div class="col ${k}"><h3><span>${LIFE[k]}</span><span>${by[k].length}</span></h3><div class="cards">`+
  by[k].map(c=>`<div class="cd" data-id="${c.id}"><span class="idc">${c.id}</span> ${osBadges(c)}<div class="t">${esc(c.title)}</div><div class="cat">${esc(c.category)}</div>`+
  OSES.map(o=>c.os[o]?`<span style="margin-right:4px">${lifeBadge(c.os[o])}</span>`:'').join('')+'</div>').join('')+'</div></div>').join('');
 document.querySelectorAll('.cd').forEach(e=>e.onclick=()=>drawer(CASES.find(x=>x.id===e.dataset.id)))}
init(render);""")

P4 = ("4 · Family matrix", "A coverage matrix on top (family by OS by life), then the cases grouped by family; each group is a table with one status column per OS.",
"""<div class="card"><div id="ctl"></div><div id="mx"></div></div><div id="groups"></div>
<style>table.mx{border-collapse:collapse;width:100%;font-size:13px;margin-bottom:6px}.mx th{color:var(--cyan);text-align:left;padding:6px 10px;font-size:12px;text-transform:uppercase;border-bottom:1px solid var(--border2)}
.mx td{padding:6px 10px;border-bottom:1px solid var(--border)}.mx .bar2{display:flex;height:10px;border-radius:5px;overflow:hidden;background:var(--card2);min-width:160px}
.bar2 i{display:block}.bar2 .o{background:var(--pass)}.bar2 .d{background:var(--warn)}.bar2 .p{background:#475569}
details.g{background:var(--card);border:1px solid var(--border);border-radius:var(--radius);margin-bottom:12px}details.g>summary{cursor:pointer;padding:12px 18px;display:flex;gap:12px;align-items:center;list-style:none}
details.g>summary h3{font-size:15px;color:var(--cyan)}details.g[open]>summary{border-bottom:1px solid var(--border)}table.gt{border-collapse:collapse;width:100%;font-size:13px}
.gt th{background:var(--card2);padding:7px 10px;text-align:left;font-size:12px;color:var(--muted);text-transform:uppercase}.gt td{padding:8px 10px;border-bottom:1px solid var(--border);vertical-align:top}
.gt tr.r{cursor:pointer}.gt tr.r:hover td{background:rgba(0,199,230,.05)}.two{display:grid;grid-template-columns:repeat(var(--n),1fr);gap:22px;padding:6px 8px}</style>""",
"""const openIds=new Set(),openFam=new Set();
function bar(cs,o){const n={online:0,dev:0,plan:0};cs.forEach(c=>c.os[o]&&n[c.os[o].life]++);const t=n.online+n.dev+n.plan||1;
 if(!(n.online+n.dev+n.plan))return '<span class="muted">no rows</span>';
 return `<div style="display:flex;align-items:center;gap:10px"><div class="bar2" style="flex:1" title="${n.online} online / ${n.dev} dev / ${n.plan} plan"><i class="o" style="width:${100*n.online/t}%"></i><i class="d" style="width:${100*n.dev/t}%"></i><i class="p" style="width:${100*n.plan/t}%"></i></div><span class="mono muted" style="min-width:74px;font-size:12px">${n.online} / ${n.dev} / ${n.plan}</span></div>`}
function render(rows){const fams={};rows.forEach(c=>(fams[c.family]=fams[c.family]||[]).push(c));const names=Object.keys(fams).sort();
 document.getElementById('mx').innerHTML='<table class="mx"><tr><th>Family</th><th>Cases</th>'+OSES.map(o=>`<th>${OSNAME[o]||o} (online / dev / plan)</th>`).join('')+'</tr>'+
  names.map(f=>`<tr><td class="idc">${f}</td><td>${fams[f].length}</td>`+OSES.map(o=>`<td>${bar(fams[f],o)}</td>`).join('')+'</tr>').join('')+'</table>';
 document.getElementById('groups').innerHTML=names.map(f=>`<details class="g" data-f="${f}" ${openFam.has(f)?'open':''}><summary><h3>${f}</h3><span class="muted">${fams[f].length} cases</span></summary>`+
  '<table class="gt"><tr><th>ID</th><th>Test item</th><th>Category</th>'+OSES.map(o=>`<th>${OSNAME[o]||o}</th>`).join('')+'<th>Owner</th></tr>'+
  fams[f].map(c=>{const b=c.os.win||c.os[Object.keys(c.os)[0]];return `<tr class="r" data-id="${c.id}"><td class="idc">${c.id}</td><td>${esc(c.title)}</td><td class="muted">${esc(c.category)}</td>`+
   OSES.map(o=>`<td>${lifeBadge(c.os[o])}</td>`).join('')+`<td>${esc(b.Owner)}</td></tr>`+(openIds.has(c.id)?`<tr><td colspan="${4+OSES.length}"><div class="two" style="--n:${OSES.length}">`+
   OSES.map(o=>`<div><h3 style="font-size:13px;color:var(--cyan)">${OSNAME[o]||o}</h3>${detail(c,o)}</div>`).join('')+'</div></td></tr>':'')}).join('')+'</table></details>').join('');
 document.querySelectorAll('details.g').forEach(d=>d.ontoggle=()=>{d.open?openFam.add(d.dataset.f):openFam.delete(d.dataset.f)});
 document.querySelectorAll('tr.r').forEach(r=>r.onclick=()=>{const id=r.dataset.id;openIds.has(id)?openIds.delete(id):openIds.add(id);render(visible())})}
init(render);""")
