"""The /testcase page (prototype 1, second version): one wide table, no horizontal scrollbar.

Per OS (Windows, macOS, any later one) one narrow column with two states only, `done` or `spec-only`, and under `done` the
release the automation finished in (R144, R143 ...; "<=R143" when the workbook history starts after it).
"""

import re

import core

CSS = """
.page{max-width:1840px;padding:20px 18px 40px}.card{padding:14px 16px}
.wrap{overflow:visible}
#t{border-collapse:collapse;width:100%;table-layout:fixed;font-size:13px}
#t th{position:sticky;top:56px;z-index:2;background:var(--card2);color:var(--cyan);text-align:left;padding:8px 9px;font-size:11.5px;
text-transform:uppercase;letter-spacing:.5px;border-bottom:1px solid var(--border2)}
#t td{padding:8px 9px;border-bottom:1px solid var(--border);vertical-align:top;overflow-wrap:anywhere}
#t th.os,#t td.os1{text-align:center;padding-left:3px;padding-right:3px}
#t tr.row{cursor:pointer}#t tr.row:hover td{background:rgba(0,199,230,.05)}#t tr.open td{background:rgba(0,82,204,.08)}
.clamp{display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden;white-space:pre-line}
.rel{font-size:11px;color:var(--cyan);margin-top:3px;font-weight:600;font-family:'JetBrains Mono',Consolas,monospace}
.b-spec{color:var(--plan);background:var(--plan-bg);border-color:rgba(148,163,184,.3)}
.b-wrong{color:#c084fc;background:rgba(168,85,247,.14);border-color:rgba(168,85,247,.45)}
.b-unsup{color:#fbbf24;background:rgba(251,191,36,.12);border-color:rgba(251,191,36,.45)}
.b-abort{color:#f87171;background:rgba(239,68,68,.14);border-color:rgba(239,68,68,.5)}
#t td.exp{padding:14px 18px;white-space:normal}.two{display:grid;grid-template-columns:repeat(var(--n),1fr);gap:24px}
.two h3{font-size:13px;color:var(--cyan);margin-bottom:8px}.legend{font-size:12.5px;color:var(--muted);margin:2px 0 12px;max-width:1500px}
.bar select{min-width:150px;max-width:240px}
#t tr.cur td{background:rgba(245,179,1,.08)}#t tr.cur td.idc{box-shadow:inset 4px 0 0 #f5b301}
.tag{display:inline-block;margin-top:4px;padding:1px 6px;border-radius:4px;font-size:10.5px;font-weight:700;letter-spacing:.3px;font-family:'JetBrains Mono',Consolas,monospace}
.t-wrong{color:#1d0536;background:#c084fc}.t-new{color:#1a1200;background:#f5b301}.t-done{color:#04230f;background:#3ddc84}
"""

BODY = """<div class="card"><div id="ctl"></div><div class="legend" id="legend"></div>
<div class="wrap"><table id="t"><colgroup>
<col style="width:98px"><col style="width:11.5%"><col style="width:8.5%"><col style="width:100px"><col style="width:100px">
<col><col style="width:15%"><col style="width:12%"><col style="width:8%"><col style="width:78px"></colgroup>
<thead></thead><tbody></tbody></table></div></div>"""

JS = r"""
function start(DATA){
const OSES=DATA.oses,CASES=[...DATA.cases].sort((a,b)=>a.id.localeCompare(b.id,'en',{numeric:true})),OSNAME={win:'Windows',mac:'macOS'};
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const isDone=b=>b&&b.life==='online';
const ownerShort=s=>String(s==null?'':s).replace(/\s*\(.*$/,'').trim();  // the table shows the name only; the opened row keeps the full note
const relLabel=b=>isDone(b)?b.released:'';
const RELS=[...new Set(CASES.flatMap(c=>OSES.map(o=>c.os[o]).filter(isDone).map(relLabel)))].sort().reverse();
const FAMS=[...new Set(CASES.map(c=>c.family))].sort();
const isWrong=b=>b&&b.life==='invalid';  // the block is marked wrong spec: shown in purple, never counted as a case to do
const isWrongCase=c=>Object.values(c.os).length>0&&Object.values(c.os).every(isWrong);
const isDoneCase=c=>OSES.some(o=>isDone(c.os[o]));
const STATES={all:['All states',()=>true],done:['Done',isDoneCase],spec:['Spec only',c=>!isDoneCase(c)&&!isWrongCase(c)],wrong:['Wrong spec',isWrongCase]};
const CRE=[...new Set(CASES.map(c=>c.created_in).filter(Boolean))].sort().reverse();
const CUR=[...new Set([...CRE,...RELS])].filter(x=>/^R\d+$/.test(x)).sort((a,b)=>parseInt(b.slice(1))-parseInt(a.slice(1)))[0]||'';
const isNew=c=>!!CUR&&c.created_in===CUR;
const isDoneCur=c=>!!CUR&&OSES.some(o=>isDone(c.os[o])&&relLabel(c.os[o])===CUR);
const CURS={all:['Any case',()=>true],new:['New in '+CUR,isNew],done:['Done in '+CUR,isDoneCur],either:['New or done in '+CUR,c=>isNew(c)||isDoneCur(c)]};
const S={q:'',family:'all',state:'all',os:'all',rel:'all',cre:'all',cur:'all'};
const osOf=c=>S.os==='all'?OSES:[S.os];
const famOk=c=>S.family==='all'||c.family===S.family;
function visible(){const q=S.q.toLowerCase();return CASES.filter(c=>{
 if(!famOk(c)||!STATES[S.state][1](c))return false;
 if(S.os!=='all'&&!c.os[S.os])return false;
 if(S.rel!=='all'&&!osOf(c).some(o=>isDone(c.os[o])&&relLabel(c.os[o])===S.rel))return false;
 if(S.cre!=='all'&&c.created_in!==S.cre)return false;
 if(S.cur!=='all'&&!CURS[S.cur][1](c))return false;
 if(q&&!(c.id+' '+JSON.stringify(c.os)).toLowerCase().includes(q))return false;return true})}
function osCell(b,wrongCase){if(wrongCase||isWrong(b))return `<span class="badge b-abort" title="${esc((b&&b.invalid_reason)||'wrong spec: will not be automated')}">aborted</span>`;
 if(!b)return '<span class="badge b-spec" title="no row for this OS in the spec yet">spec-only</span>';
 if(b.life==='unsupported')return `<span class="badge b-unsup" title="${esc(b['Execution Steps']||'this case cannot run on this OS')}">unsupported</span>`;
 const tip=esc(b.Status)+(b.plan_only?' | plan only, not a row of the workbook: '+esc(b.plan_only):'')+(b.ready_on?' | ready on main '+b.ready_on+' ('+esc(b.ready_commit)+')':(b.done_on?' | done in the workbook on '+b.done_on+(b.or_earlier?' (first commit of the workbook history)':''):''));
 return isDone(b)?`<span class="badge b-online" title="${tip}">done</span><div class="rel">${relLabel(b)}</div>`:`<span class="badge b-spec" title="${tip}">spec-only</span>`}
const COLS=['Test Item','Category','Status','Execution Steps','Pass Criteria','Failure Impact','IMF/Escalation Correlation','Owner'];
function detail(c,o){const b=c.os[o];if(!b)return '<p class="muted">No row for this OS.</p>';
 return '<dl class="kv">'+COLS.map(k=>`<dt>${k}</dt><dd>${esc(b[k])}</dd>`).join('')+(c.created?`<dt>Created</dt><dd>${esc(c.created.slice(0,10))} (${esc(c.created_in)})</dd>`:'')+(b.plan_only?`<dt>Plan only</dt><dd>${esc(b.plan_only)} (not a row of the spec workbook)</dd>`:'')+(isWrong(b)?`<dt>Wrong spec</dt><dd style="color:#c084fc">${esc(b.invalid_reason)}</dd>`:'')+(b.manual?`<dt>API edit</dt><dd>${esc(b.manual)}</dd>`:'')+(b.ready_on?`<dt>Ready on main</dt><dd>${esc(b.ready_on)} · commit ${esc(b.ready_commit)} · ${esc(b.ready_test)}</dd>`:'')+(isDone(b)?`<dt>Released</dt><dd>${esc(relLabel(b))} (${esc(b.released_note)})</dd>`:'')+'</dl>'}
const head=['ID','Test item','Category',...OSES.map(o=>OSNAME[o]||o),'Steps','Pass criteria','Failure impact','IMF / escalation','Owner'];
document.querySelector('#t thead').innerHTML='<tr>'+head.map((h,i)=>`<th class="${i>=3&&i<3+OSES.length?'os':''}">${h}</th>`).join('')+'</tr>';
document.getElementById('legend').innerHTML='<b>Released</b> = the release the automation finished in. A case that turned done before the first R144-final report is R144, before the first R143-final report R143, and so on; anything before the R141-final report is R141 (the R140 final report was built after the fact, so it is not used); after the newest final report it is the next release (R145 while 144 is the newest final; once R145-final exists, a later case is R146). When a case turned done is read from the workbook history, which starts on 2026-10-05. <b>Created in</b> = the release a case first appeared in, one rule for every case: the earlier of the day its test first reached main (the commit time of its oldest OS) and the day its spec row first appeared, taken to a release by the same rule; a case whose row was already in the first commit of the workbook history has a lost real date and is dated 2026-08-20, so it is R141; a case made through the API is created on the day it was added. <b>Highlighted rows</b> belong to the newest release'+(CUR?' ('+CUR+')':'')+': the yellow NEW tag = the case first appeared in it, the green DONE tag = its automation finished in it; the Current release filter lists them.';
const open=new Set();
function render(rows){const tb=document.querySelector('#t tbody');
 tb.innerHTML=rows.map(c=>{const b=c.os.win||c.os[Object.keys(c.os)[0]];const o=open.has(c.id);
  const anyWrong=c=>Object.values(c.os).some(isWrong);
  const why=c=>{const b=Object.values(c.os).find(isWrong);return esc((b&&b.invalid_reason)||'wrong spec')};
  const tags=(anyWrong(c)?`<div><span class="tag t-wrong" title="${why(c)}">WRONG SPEC</span></div>`:'')+(isNew(c)?`<div><span class="tag t-new" title="first appeared in ${CUR}">NEW ${CUR}</span></div>`:'')+(isDoneCur(c)?`<div><span class="tag t-done" title="automation finished in ${CUR}">DONE ${CUR}</span></div>`:'');
  let h=`<tr class="row ${(isNew(c)||isDoneCur(c))?'cur ':''}${o?'open':''}" data-id="${c.id}"><td class="idc">${c.id}${tags}</td><td>${esc(c.title)}</td><td class="muted">${esc(c.category)}</td>`+
   OSES.map(x=>`<td class="os1">${osCell(c.os[x],isWrongCase(c))}</td>`).join('')+
   `<td><div class="clamp">${esc(b['Execution Steps'])}</div></td><td><div class="clamp">${esc(b['Pass Criteria'])}</div></td>`+
   `<td><div class="clamp">${esc(b['Failure Impact'])}</div></td><td class="muted"><div class="clamp">${esc(b['IMF/Escalation Correlation'])}</div></td><td>${esc(ownerShort(b.Owner))}</td></tr>`;
  if(o)h+=`<tr class="open"><td class="exp" colspan="${head.length}"><div class="two" style="--n:${OSES.length}">`+
   OSES.map(x=>`<div><h3>${OSNAME[x]||x}</h3>${detail(c,x)}</div>`).join('')+'</div></td></tr>';return h}).join('');
 tb.querySelectorAll('tr.row').forEach(r=>r.onclick=()=>{const id=r.dataset.id;open.has(id)?open.delete(id):open.add(id);render(visible())})}
function sel(id,label,opts,cur){return `<span class="grp"><label class="lbl" for="${id}">${label}</label><select id="${id}">${opts.map(([v,t])=>`<option value="${v}" ${cur===v?'selected':''}>${esc(t)}</option>`).join('')}</select></span>`}
function controls(){
 const fam=[['all','All families ('+CASES.length+')'],...FAMS.map(f=>[f,f+' ('+CASES.filter(c=>c.family===f).length+')'])];
 const st=Object.keys(STATES).map(k=>[k,STATES[k][0]+(k==='all'?'':' ('+CASES.filter(STATES[k][1]).length+')')]);
 return `<div class="bar"><input type="search" id="q" placeholder="Search id, title, steps…">`+
  sel('family','Family',fam,S.family)+sel('state','State',st,S.state)+
  sel('os','OS',[['all','All OS'],...OSES.map(o=>[o,OSNAME[o]||o])],S.os)+
  sel('rel','Released',[['all','All releases'],...RELS.map(r=>[r,r])],S.rel)+sel('cre','Created in',[['all','Any time'],...CRE.map(r=>[r,r])],S.cre)+(CUR?sel('cur','Current release',Object.keys(CURS).map(k=>[k,CURS[k][0]+(k==='all'?'':' ('+CASES.filter(CURS[k][1]).length+')')]),S.cur):'')+`<span class="count" id="count"></span></div>`}
function draw(){const root=document.getElementById('ctl');root.innerHTML=controls();const q=document.getElementById('q');q.value=S.q;
 q.oninput=e=>{S.q=e.target.value;render(visible());cnt()};
 ['family','state','os','rel','cre','cur'].forEach(k=>{const el=document.getElementById(k);if(el)el.onchange=e=>{S[k]=e.target.value;draw()}});
 cnt();render(visible())}
function cnt(){document.getElementById('count').textContent=visible().length+' of '+CASES.length+' cases'}
draw();
const cs=document.getElementById('catsum');if(cs)cs.textContent=DATA.summary_text||'';
document.getElementById('built').textContent=DATA.built_at?('Data built '+DATA.built_at.replace('T',' ').replace('+00:00',' UTC')+' from main '+(DATA.main_sha||'?')+' and spec '+(DATA.spec_sha||'?')+' (refreshed every midnight).'):'Data embedded in this file (not the live snapshot).';
}
fetch('/testcase/data.json',{cache:'no-store'}).then(r=>r.ok?r.json():null).catch(()=>null).then(d=>start(d&&d.cases?d:DATA));
"""


def bump(css):
    """Every font-size one pixel larger (asked for on 2026-12-01)."""
    return re.sub(r"font-size:(\d+(?:\.\d+)?)px", lambda m: "font-size:%gpx" % (float(m.group(1)) + 1), css)


def html(data_json):
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Test cases</title>"
        '<link rel="icon" type="image/svg+xml" href="/favicon.svg">'
        '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">'
        f"<style>{bump(core.CSS + CSS)}</style></head><body>{core.NAV.format(links='')}"
        f'<div class="page"><h1>Test cases</h1><p class="muted" style="margin-bottom:10px">Every case of the merged spec; '
        f"one narrow column per OS; click a row for the full text. <span id='built'></span></p><p class='muted' id='catsum' style='margin-bottom:10px'></p>{BODY}</div>"
        f"<script>const DATA={data_json};\n{JS}</script></body></html>"
    )
