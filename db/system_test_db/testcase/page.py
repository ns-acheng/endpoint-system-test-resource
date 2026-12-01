"""The /testcase page (prototype 1, second version): one wide table, no horizontal scrollbar.

Per OS (Windows, macOS, any later one) one narrow column with two states only, `done` or `spec-only`, and under `done` the
release the automation finished in (R144, R143 ...; "<=R143" when the workbook history starts after it).
"""

import core

CSS = """
.page{max-width:1840px;padding:20px 18px 40px}.card{padding:14px 16px}
.wrap{overflow-x:hidden;overflow-y:auto;max-height:calc(100vh - 250px)}
#t{border-collapse:collapse;width:100%;table-layout:fixed;font-size:13px}
#t th{position:sticky;top:0;z-index:2;background:var(--card2);color:var(--cyan);text-align:left;padding:8px 9px;font-size:11.5px;
text-transform:uppercase;letter-spacing:.5px;border-bottom:1px solid var(--border2)}
#t td{padding:8px 9px;border-bottom:1px solid var(--border);vertical-align:top;overflow-wrap:anywhere}
#t th.os,#t td.os1{text-align:center;padding-left:3px;padding-right:3px}
#t tr.row{cursor:pointer}#t tr.row:hover td{background:rgba(0,199,230,.05)}#t tr.open td{background:rgba(0,82,204,.08)}
.clamp{display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden;white-space:pre-line}
.rel{font-size:11px;color:var(--cyan);margin-top:3px;font-weight:600;font-family:'JetBrains Mono',Consolas,monospace}
.b-spec{color:var(--plan);background:var(--plan-bg);border-color:rgba(148,163,184,.3)}
#t td.exp{padding:14px 18px;white-space:normal}.two{display:grid;grid-template-columns:repeat(var(--n),1fr);gap:24px}
.two h3{font-size:13px;color:var(--cyan);margin-bottom:8px}.legend{font-size:12.5px;color:var(--muted);margin:2px 0 12px;max-width:1500px}
.bar select{max-width:150px}
"""

BODY = """<div class="card"><div id="ctl"></div><div class="legend" id="legend"></div>
<div class="wrap"><table id="t"><colgroup>
<col style="width:92px"><col style="width:12%"><col style="width:9%"><col style="width:84px"><col style="width:84px">
<col><col style="width:15%"><col style="width:12%"><col style="width:8%"><col style="width:78px"></colgroup>
<thead></thead><tbody></tbody></table></div></div>"""

JS = r"""
const OSES=DATA.oses,CASES=DATA.cases,OSNAME={win:'Windows',mac:'macOS'};
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const isDone=b=>b&&b.life==='online';
const relLabel=b=>isDone(b)?((b.or_earlier?'≤':'')+b.released):'';
const RELS=[...new Set(CASES.flatMap(c=>OSES.map(o=>c.os[o]).filter(isDone).map(relLabel)))].sort().reverse();
const FILTERS={family:{All:()=>true,IPC:c=>c.family==='IPC'||/IPC/.test(c.category),Stress:c=>c.family==='STRESS'},
 state:{All:()=>true,Done:c=>OSES.some(o=>isDone(c.os[o])),'Spec only':c=>!OSES.some(o=>isDone(c.os[o]))}};
const S={q:'',family:'All',state:'All',os:'all',rel:'all'};
const osOf=c=>S.os==='all'?OSES:[S.os];
function visible(){const q=S.q.toLowerCase();return CASES.filter(c=>{
 if(!FILTERS.family[S.family](c)||!FILTERS.state[S.state](c))return false;
 if(S.os!=='all'&&!c.os[S.os])return false;
 if(S.rel!=='all'&&!osOf(c).some(o=>isDone(c.os[o])&&relLabel(c.os[o])===S.rel))return false;
 if(q&&!(c.id+' '+JSON.stringify(c.os)).toLowerCase().includes(q))return false;return true})}
function chips(g){return Object.keys(FILTERS[g]).map(k=>{const n=CASES.filter(FILTERS[g][k]).length;
 return `<button class="chip ${S[g]===k?'on':''}" data-g="${g}" data-k="${k}">${k}<span class="n">${n}</span></button>`}).join('')}
function osCell(b){if(!b)return '<span class="muted">—</span>';
 const tip=esc(b.Status)+(b.done_on?' | done in the workbook on '+b.done_on+(b.or_earlier?' (or earlier)':''):'');
 return isDone(b)?`<span class="badge b-online" title="${tip}">done</span><div class="rel">${relLabel(b)}</div>`:`<span class="badge b-spec" title="${tip}">spec-only</span>`}
const COLS=['Test Item','Category','Status','Execution Steps','Pass Criteria','Failure Impact','IMF/Escalation Correlation','Owner'];
function detail(c,o){const b=c.os[o];if(!b)return '<p class="muted">No row for this OS.</p>';
 return '<dl class="kv">'+COLS.map(k=>`<dt>${k}</dt><dd>${esc(b[k])}</dd>`).join('')+(isDone(b)?`<dt>Released</dt><dd>${esc(relLabel(b))} (${esc(b.released_note)})</dd>`:'')+'</dl>'}
const head=['ID','Test item','Category',...OSES.map(o=>OSNAME[o]||o),'Steps','Pass criteria','Failure impact','IMF / escalation','Owner'];
document.querySelector('#t thead').innerHTML='<tr>'+head.map((h,i)=>`<th class="${i>=3&&i<3+OSES.length?'os':''}">${h}</th>`).join('')+'</tr>';
document.getElementById('legend').innerHTML='<b>done</b> = Status automated-done or automated; <b>spec-only</b> = every other Status (planned, in progress, implemented; hover for the real word). '+
 'Under done, <b>R144</b> = the release the automation finished in: a case that turned done before the first R144-final report is R144, before the first R143-final report R143, and so on; '+
 '<b>≤R143</b> = already done at the oldest commit of the workbook history (2026-10-05), so the real release may be earlier.';
const open=new Set();
function render(rows){const tb=document.querySelector('#t tbody');
 tb.innerHTML=rows.map(c=>{const b=c.os.win||c.os[Object.keys(c.os)[0]];const o=open.has(c.id);
  let h=`<tr class="row ${o?'open':''}" data-id="${c.id}"><td class="idc">${c.id}</td><td>${esc(c.title)}</td><td class="muted">${esc(c.category)}</td>`+
   OSES.map(x=>`<td class="os1">${osCell(c.os[x])}</td>`).join('')+
   `<td><div class="clamp">${esc(b['Execution Steps'])}</div></td><td><div class="clamp">${esc(b['Pass Criteria'])}</div></td>`+
   `<td><div class="clamp">${esc(b['Failure Impact'])}</div></td><td class="muted"><div class="clamp">${esc(b['IMF/Escalation Correlation'])}</div></td><td>${esc(b.Owner)}</td></tr>`;
  if(o)h+=`<tr class="open"><td class="exp" colspan="${head.length}"><div class="two" style="--n:${OSES.length}">`+
   OSES.map(x=>`<div><h3>${OSNAME[x]||x}</h3>${detail(c,x)}</div>`).join('')+'</div></td></tr>';return h}).join('');
 tb.querySelectorAll('tr.row').forEach(r=>r.onclick=()=>{const id=r.dataset.id;open.has(id)?open.delete(id):open.add(id);render(visible())})}
function controls(){return `<div class="bar"><input type="search" id="q" placeholder="Search id, title, steps…">
 <span class="grp"><span class="lbl">Family</span>${chips('family')}</span><span class="grp"><span class="lbl">State</span>${chips('state')}</span>
 <span class="grp"><span class="lbl">OS</span><select id="os"><option value="all">All</option>${OSES.map(o=>`<option value="${o}" ${S.os===o?'selected':''}>${OSNAME[o]||o}</option>`).join('')}</select></span>
 <span class="grp"><span class="lbl">Released</span><select id="rel"><option value="all">All</option>${RELS.map(r=>`<option ${S.rel===r?'selected':''}>${r}</option>`).join('')}</select></span>
 <span class="count" id="count"></span></div>`}
function draw(){const root=document.getElementById('ctl');root.innerHTML=controls();const q=document.getElementById('q');q.value=S.q;
 q.oninput=e=>{S.q=e.target.value;render(visible());cnt()};
 root.querySelectorAll('.chip').forEach(b=>b.onclick=()=>{S[b.dataset.g]=b.dataset.k;draw()});
 document.getElementById('os').onchange=e=>{S.os=e.target.value;draw()};document.getElementById('rel').onchange=e=>{S.rel=e.target.value;draw()};
 cnt();render(visible())}
function cnt(){document.getElementById('count').textContent=visible().length+' of '+CASES.length+' cases'}
function apiDlg(){document.getElementById('api').showModal()}
draw();
"""


def html(data_json):
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Test cases</title>"
        '<link rel="icon" type="image/svg+xml" href="/favicon.svg">'
        '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">'
        f"<style>{core.CSS}{CSS}</style></head><body>{core.NAV.format(links='')}"
        f'<div class="page"><h1>Test cases</h1><p class="muted" style="margin-bottom:10px">Every case of the merged spec; '
        f"one narrow column per OS; click a row for the full text.</p>{BODY}</div>{core.API_DIALOG}"
        f"<script>const DATA={data_json};\n{JS}</script></body></html>"
    )
