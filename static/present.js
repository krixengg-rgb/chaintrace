// ChainTrace v40 item 6: court presentation mode. Full-screen, step-by-step walkthrough of the case's fund flows in time order,
// with large text, UK + UTC times, explorer links, an exhibit reference, and a persistent "lead, not evidence" caveat.
// Read-only: it never changes the case. Keyboard: -> / Space / PageDown next, <- / PageUp previous, Home / End first / last, Esc exit, F fullscreen.
(()=>{
const E=s=>typeof esc==='function'?esc(s):String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const css=document.createElement('style');css.textContent=`
body.ctpresent header,body.ctpresent .controls,body.ctpresent aside,body.ctpresent #drawer,body.ctpresent .toast{display:none!important}
body.ctpresent #tlp,body.ctpresent #cpp,body.ctpresent #apm.on,body.ctpresent #xcm.on,body.ctpresent #cnm.on,body.ctpresent #impm.on,body.ctpresent #inm.on,body.ctpresent #ltm.on,body.ctpresent #lossm.on,body.ctpresent #mnm.on,body.ctpresent #pom.on,body.ctpresent #rptm.on,body.ctpresent #scrm.on,body.ctpresent #shm.on,body.ctpresent #stm.on,body.ctpresent #tmm.on{display:none!important}
body.ctpresent main{padding:0}
body.ctpresent .gtools{display:none!important}
@media (max-width:900px){body.ctpresent,body.ctpresent main{height:100dvh;overflow:hidden}body.ctpresent main{flex:1}body.ctpresent #gwrap{flex:1;height:auto;min-height:0}}body.ctpresent #gwrap{border:0;border-radius:0}
#pr-top{position:fixed;top:0;left:0;right:0;z-index:90;display:none;align-items:center;gap:14px;padding:10px 16px;background:rgba(7,10,18,.94);border-bottom:1px solid var(--line);font-size:18px}
body.ctpresent #pr-top{display:flex}
#pr-top .exh{font-weight:700;color:#ffe3a3;white-space:nowrap}#pr-top .nm{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#pr-top .cav{margin-left:auto;font-size:14px;color:#ffc2cd;border:1px dashed rgba(255,77,109,.6);border-radius:8px;padding:3px 8px;white-space:nowrap}
#pr-cap{position:fixed;left:0;right:0;bottom:0;z-index:90;display:none;background:rgba(7,10,18,.95);border-top:1px solid var(--line);padding:14px 18px 12px}
body.ctpresent #pr-cap{display:block}
#pr-cap .step{font-size:15px;color:var(--mut);margin-bottom:4px}
#pr-cap .main{font-size:26px;line-height:1.3;font-weight:600;overflow-wrap:anywhere}
#pr-cap .sub{font-size:17px;margin-top:6px;color:#c9d3ee;overflow-wrap:anywhere}
#pr-cap .ctl{display:flex;gap:8px;align-items:center;margin-top:10px;flex-wrap:wrap}
#pr-cap button{font-size:16px;padding:8px 14px}
#pr-bar{flex:1;height:6px;border-radius:3px;background:rgba(255,255,255,.1);overflow:hidden;min-width:80px}#pr-bar i{display:block;height:100%;background:#8caaff}
#pr-list{max-height:30vh;overflow:auto;margin-top:8px;font-size:14px;display:none}#pr-list.on{display:block}
#pr-top .ltog{font-size:13px;display:inline-flex;align-items:center;gap:5px;border:1px solid var(--line);border-radius:8px;padding:3px 8px;cursor:pointer;white-space:nowrap;color:#ffd98a}
#pr-lead{display:inline-block;font-size:14px;font-weight:700;color:#1a1200;background:#f6c945;border-radius:6px;padding:1px 8px;margin-right:8px;vertical-align:middle}
#pr-list .ld{color:#f6c945;font-weight:700}
#pr-list div{padding:3px 4px;border-bottom:1px solid var(--line);cursor:pointer}#pr-list div.cur{background:rgba(140,170,255,.14)}
body.ctpresent .cy-present-dim{opacity:.18}
@media (max-width:700px){#pr-top{font-size:14px;padding:8px 10px;gap:8px;flex-wrap:wrap}#pr-top .cav{font-size:11px;margin-left:0}#pr-cap{padding:10px 12px}#pr-cap .main{font-size:18px}#pr-cap .sub{font-size:13px}#pr-cap button{font-size:14px;padding:6px 10px}}`;
document.head.appendChild(css);
const anchor=document.getElementById('teambtn')||document.getElementById('approvalsbtn')||document.getElementById('monerobtn');
if(anchor){const b=document.createElement('button');b.className='btn';b.id='presentbtn';b.title='Court presentation mode: step through the fund flows in time order (read-only)';b.textContent='⚖️ Present';anchor.after(b);b.onclick=()=>ctPresent(true)}
const top=document.createElement('div');top.id='pr-top';document.body.appendChild(top);
try{cy.style().selector('.cy-present-dim').style({'opacity':0.15}).selector('.pr-cur').style({'opacity':1}).selector('edge.pr-cur').style({'width':6,'line-color':'#ffd166','target-arrow-color':'#ffd166'}).selector('node.pr-cur').style({'border-width':4,'border-color':'#ffd166'}).selector('.pr-lead-hidden').style({'display':'none'}).selector('edge.pr-lead-shown').style({'line-style':'dashed','line-dash-pattern':[8,5],'line-color':'#f6c945','target-arrow-color':'#f6c945'}).update()}catch(e){}
const cap=document.createElement('div');cap.id='pr-cap';document.body.appendChild(cap);
const P={on:false,i:0,steps:[],exhibit:'',showLeads:false,hiddenLeads:0};
const UKF=new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/London',day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',timeZoneName:'short'});
const UF=new Intl.DateTimeFormat('en-GB',{timeZone:'UTC',day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'});
const both=t=>t?`${UKF.format(new Date(t*1000))} / ${UF.format(new Date(t*1000))} UTC`:'time unknown';
const num=v=>v==null?'':(+v).toLocaleString('en-GB',{maximumFractionDigits:8});
const shortA=a=>{a=String(a||'');return a.length>22?a.slice(0,10)+'…'+a.slice(-8):a};
function exTx(ch,tx){const b=(typeof CH!=='undefined'&&CH[ch]||{}).tx;return tx&&b?`<a target="_blank" rel="noopener" href="${b}${E(tx)}">${E(shortA(tx))}</a>`:E(shortA(tx))}
function caseName(){try{return (typeof curCase!=='undefined'&&curCase&&curCase.name)||''}catch(e){return ''}}
function caseRef(){try{return (typeof curCase!=='undefined'&&curCase&&curCase.report_meta&&curCase.report_meta.ref)||''}catch(e){return ''}}
// Heuristic-lead edges: peel-chain change heuristics, inferred swap legs, heuristic bridge / swapper hops, and transfers into or out of an
// inferred ("suggested") deposit address. Hidden from presentation steps by default; the toggle shows them, labelled as leads.
function leadKind(e){
 try{
  if(!e||!e.length||!e.isEdge())return '';
  const x=e.data('info')||{};const b=x.bridge&&typeof x.bridge==='object'?x.bridge:null;const k=[];
  if(e.data('peel')||x.peel)k.push('peel-chain heuristic');
  if(e.data('swapleg')==='inferred')k.push('inferred swap leg');
  if((b&&b.method==='heuristic'))k.push('heuristic bridge / swapper hop');
  else if(e.data('heur')||x.heuristic||x.lead||(x.flags||[]).includes('heuristic')||e.hasClass('heur'))k.push('heuristic lead');
  const sg=e.connectedNodes().some(n=>{const i=n.data('info')||{};return !!(n.data('sugg')||i.suggested)});
  if(sg)k.push('inferred deposit address');
  return [...new Set(k)].join(', ');
 }catch(err){return ''}}
function leadEdges(){try{return cy.edges().filter(e=>!!leadKind(e))}catch(e){return null}}
function applyLeadVisibility(){
 try{const L=leadEdges();if(!L)return;
  if(P.on&&!P.showLeads){L.addClass('pr-lead-hidden');
   L.connectedNodes().forEach(n=>{const es=n.connectedEdges();if(es.length&&es.every(x=>x.hasClass('pr-lead-hidden')))n.addClass('pr-lead-hidden')})}
  else {cy.elements().removeClass('pr-lead-hidden');
   if(P.on&&P.showLeads)L.addClass('pr-lead-shown')}
  if(!P.on||!P.showLeads)cy.elements().removeClass('pr-lead-shown');
 }catch(e){}}
function buildSteps(){
 let R=[];try{R=typeof ctTlRows==='function'?ctTlRows():[]}catch(e){R=[]}
 R=R.filter(r=>r.src&&r.dst);
 R.forEach(r=>{r.leadKind=leadKind(cy.getElementById(r.id));r.isLead=!!r.leadKind||!!r.lead});
 P.hiddenLeads=P.showLeads?0:R.filter(r=>r.isLead).length;
 if(!P.showLeads)R=R.filter(r=>!r.isLead);
 const steps=[{kind:'title'}];
 R.forEach((r,k)=>steps.push({kind:'flow',r,n:k+1}));
 steps.push({kind:'end',n:R.length});
 return steps}
// Fit elements into the graph area between the top bar and the caption (cytoscape's fit padding is uniform on all sides).
function fitInto(eles){
 try{
  cy.resize();
  const W=cy.width(),H=cy.height();
  const topB=Math.min(top.getBoundingClientRect().bottom+16,H/3);
  const capT=cap.getBoundingClientRect().top;const botB=Math.max(topB+60,(capT>0?capT:H)-16);
  const side=24;
  const bb=eles.boundingBox({includeLabels:true,includeOverlays:false});
  if(!isFinite(bb.w)||!isFinite(bb.h))return;
  const aw=Math.max(40,W-2*side),ah=Math.max(40,botB-topB);
  let z=Math.min(aw/Math.max(bb.w,1),ah/Math.max(bb.h,1));
  z=Math.max(cy.minZoom(),Math.min(z,cy.maxZoom(),3));
  const cx=(bb.x1+bb.x2)/2,cyy=(bb.y1+bb.y2)/2;
  const pan={x:W/2-z*cx,y:(topB+botB)/2-z*cyy};
  cy.stop();cy.animate({zoom:z,pan},{duration:450});
 }catch(e){}}
function highlight(step){
 try{
  cy.batch(()=>{cy.elements().removeClass('pr-cur');cy.elements().addClass('cy-present-dim');
   if(step.kind==='flow'){const e=cy.getElementById(step.r.id);if(e.length){e.removeClass('cy-present-dim').addClass('pr-cur');e.connectedNodes().removeClass('cy-present-dim').addClass('pr-cur')}}
   else cy.elements().removeClass('cy-present-dim')});
  if(step.kind==='flow'){const e=cy.getElementById(step.r.id);fitInto(e.length?e.union(e.connectedNodes()):cy.elements())}
  else fitInto(cy.elements());
 }catch(e){}}
function leadCount(){return P.steps.filter(s=>s.kind==='flow'&&s.r.isLead).length}
function caption(step){
 const total=P.steps.filter(s=>s.kind==='flow').length;
 if(step.kind==='title'){
  return `<div class="step">Court presentation · title</div><div class="main">${E(caseName()||'Case graph')}</div>
   <div class="sub">${caseRef()?`Case reference: ${E(caseRef())} · `:''}${total} fund flow(s) on this graph, shown in time order.${P.hiddenLeads?` ${P.hiddenLeads} heuristic-lead flow(s) hidden (use “Show leads” to include them).`:''}${P.showLeads&&leadCount()?` Includes ${leadCount()} heuristic-lead flow(s), labelled LEAD.`:''} Use → / Space for the next step.</div>`}
 if(step.kind==='end'){
  return `<div class="step">End of presentation</div><div class="main">${total} fund flow(s) presented</div>
   <div class="sub">Lead, not evidence. Labels and attributions are leads from their cited sources; corroborate before relying on them in court.</div>`}
 const r=step.r;const amt=r.amt!=null?`${num(r.amt)} ${E(r.unit||'')}`:'amount unknown';
 const usd=r.usd!=null?` · ≈ $${Math.round(r.usd).toLocaleString('en-GB')}${r.gbp!=null?` / £${Math.round(r.gbp).toLocaleString('en-GB')}`:''}`:'';
 return `<div class="step">Step ${step.n} of ${total} · ${E(both(r.t))}${r.bridge?' · cross-chain bridge hop':''}</div>
  <div class="main">${r.isLead?`<span id="pr-lead">LEAD · ${E(r.leadKind||'heuristic')} · not evidence</span> `:''}${E(r.sn||shortA(r.src))} → ${E(r.tn||shortA(r.dst))}: ${amt}${usd}</div>
  <div class="sub"><span style="font-family:var(--mono,monospace)">${E(r.src)}</span> → <span style="font-family:var(--mono,monospace)">${E(r.dst)}</span>${r.tx?` · tx ${exTx(r.ch,r.tx)}`:''}${r.count>1?` · ${r.count} transfers grouped`:''}</div>`}
function render(){
 const step=P.steps[P.i]||{kind:'title'};
 top.innerHTML=`<span class="exh">${P.exhibit?`Exhibit ${E(P.exhibit)}`:'Court presentation'}</span><span class="nm">${E(caseName()||'')}${caseRef()?` · ${E(caseRef())}`:''}</span>
  <span class="cav">Lead, not evidence</span><label class="ltog" title="Heuristic leads (peel chains, inferred swaps, heuristic bridge / swapper hops, inferred deposit addresses) are hidden by default"><input type="checkbox" id="pr-leads" ${P.showLeads?'checked':''} onchange="ctPresentLeads(this.checked)"> Show leads${leadTotal()?` (${leadTotal()})`:''}</label><button class="btn sm" onclick="ctPresentList()">☰ Steps</button><button class="btn sm" id="pr-pdf" onclick="ctPresentPDF()" title="Download a PDF handout: one step per page with a graph snapshot, caption, amounts (coin + GBP), UK + UTC times and the exhibit reference">⤓ PDF handout</button><button class="btn sm" onclick="ctPresentFull()">⛶ Full screen</button><button class="btn sm" onclick="ctPresent(false)">✕ Exit</button>`;
 const flows=P.steps.filter(s=>s.kind==='flow').length;const done=step.kind==='title'?0:step.kind==='end'?flows:step.n;
 cap.innerHTML=`${caption(step)}<div class="ctl"><button class="btn" onclick="ctPresentGo(-1)">◀ Previous</button><button class="btn pri" onclick="ctPresentGo(1)">Next ▶</button>
  <div id="pr-bar"><i style="width:${flows?Math.round(done/flows*100):0}%"></i></div><span class="dim" style="font-size:13px">${done}/${flows}</span>
  <label class="dim" style="font-size:13px">Exhibit <input id="pr-exh" value="${E(P.exhibit)}" placeholder="e.g. AB/3" style="width:90px;background:rgba(0,0,0,.3);border:1px solid var(--line);border-radius:6px;color:var(--txt);padding:3px 6px" onchange="ctPresentExhibit(this.value)"></label></div>
  <div id="pr-list" class="${P.list?'on':''}">${P.steps.map((s,k)=>`<div class="${k===P.i?'cur':''}" onclick="ctPresentJump(${k})">${s.kind==='title'?'Title':s.kind==='end'?'End':`${s.n}. ${E(both(s.r.t))} · ${s.r.isLead?'<span class="ld">LEAD</span> ':''}${E(s.r.sn||shortA(s.r.src))} → ${E(s.r.tn||shortA(s.r.dst))} · ${num(s.r.amt)} ${E(s.r.unit||'')}`}</div>`).join('')}</div>`;
 highlight(step);
 applyLeadVisibility();
 window.CT_PRESENT={on:P.on,index:P.i,steps:P.steps.length,flows,kind:step.kind,exhibit:P.exhibit,showLeads:P.showLeads,hiddenLeads:P.hiddenLeads,leadFlows:leadCount(),
  leadEdgesHidden:(()=>{try{return cy.edges('.pr-lead-hidden').length}catch(e){return 0}})()}}
function leadTotal(){try{let R=typeof ctTlRows==='function'?ctTlRows():[];return R.filter(r=>r.src&&r.dst&&(leadKind(cy.getElementById(r.id))||r.lead)).length}catch(e){return 0}}
window.ctPresentLeads=function(on){if(!P.on)return;const cur=P.steps[P.i];const curId=cur&&cur.r?cur.r.id:null;P.showLeads=!!on;P.steps=buildSteps();
 let k=curId?P.steps.findIndex(s=>s.r&&s.r.id===curId):-1;if(k<0)k=cur&&cur.kind==='end'?P.steps.length-1:0;P.i=k;render()};
window.ctPresent=function(on=true){
 if(on&&!P.on){if(!P.exhibit&&!P.exhibitFromUrl)P.exhibit=caseExhibit();P.steps=buildSteps();P.i=0;P.on=true;document.body.classList.add('ctpresent');
  try{cy.resize()}catch(e){}
  if(!P.steps.some(s=>s.kind==='flow'))toast('No fund flows on the graph to present');
  try{if(typeof ctAudit==='function')ctAudit('present.start',{flows:P.steps.filter(s=>s.kind==='flow').length})}catch(e){}}
 else if(!on&&P.on){P.on=false;document.body.classList.remove('ctpresent');try{cy.elements().removeClass('cy-present-dim pr-cur pr-lead-hidden pr-lead-shown')}catch(e){}
  if(document.fullscreenElement)document.exitFullscreen().catch(()=>{});window.CT_PRESENT={on:false};
  try{setTimeout(()=>{cy.resize();cy.fit(undefined,40)},50)}catch(e){}}
 if(P.on)render()};
window.ctPresentGo=d=>{if(!P.on)return;P.i=Math.max(0,Math.min(P.steps.length-1,P.i+d));render()};
window.ctPresentJump=k=>{P.i=Math.max(0,Math.min(P.steps.length-1,k));render()};
window.ctPresentList=()=>{P.list=!P.list;render()};
// Exhibit reference is saved in the open case (curCase.present.exhibit, IndexedDB) so it comes back when the case is reopened.
function caseExhibit(){try{return (typeof curCase!=='undefined'&&curCase&&curCase.present&&curCase.present.exhibit)||''}catch(e){return ''}}
async function saveExhibit(v){try{
  if((typeof curCase==='undefined'||!curCase)&&typeof ensureCase==='function')await ensureCase();   // no case open yet: create one so the exhibit is kept
  if(typeof curCase!=='undefined'&&curCase){curCase.present=Object.assign({},curCase.present||{},{exhibit:v});if(typeof persist==='function')await persist();return true}}catch(e){}return false}
window.ctPresentExhibit=v=>{P.exhibit=String(v||'').trim().slice(0,30);saveExhibit(P.exhibit);render()};
// PDF handout: one presentation step per landscape A4 page = graph snapshot (as shown for that step) + caption
// (step, times UK + UTC, from -> to, amount in coin + GBP), exhibit reference, "Lead, not evidence". Built in the browser (MiniPDF).
// Convert the cytoscape PNG to JPEG and crop it to the graph area between the presentation top bar and caption.
function jpegOf(dataUrl,scale=2){return new Promise((res,rej)=>{const im=new Image();im.onload=()=>{
  let x0=0,y0=0,x1=im.naturalWidth,y1=im.naturalHeight;
  try{const tb=top.getBoundingClientRect(),cb=cap.getBoundingClientRect(),cr=cy.container().getBoundingClientRect();
   y0=Math.max(0,(tb.bottom-cr.top)*scale);y1=Math.min(im.naturalHeight,(cb.top-cr.top)*scale);
   const bb=cy.elements().filter(e=>e.visible()).renderedBoundingBox({includeLabels:true});
   if(isFinite(bb.x1)){x0=Math.max(0,(bb.x1-40)*scale);x1=Math.min(im.naturalWidth,(bb.x2+40)*scale);y0=Math.max(y0,(bb.y1-30)*scale);y1=Math.min(y1,(bb.y2+30)*scale)}
  }catch(e){}
  if(x1-x0<50||y1-y0<50){x0=0;y0=0;x1=im.naturalWidth;y1=im.naturalHeight}
  const c=document.createElement('canvas');c.width=Math.round(x1-x0);c.height=Math.round(y1-y0);
  const g=c.getContext('2d');g.fillStyle='#070a12';g.fillRect(0,0,c.width,c.height);g.drawImage(im,x0,y0,x1-x0,y1-y0,0,0,c.width,c.height);res({url:c.toDataURL('image/jpeg',0.88),w:c.width,h:c.height})};im.onerror=rej;im.src=dataUrl})}
const pdfSafe=t=>String(t??'').replace(/[\u2026]/g,'...').replace(/[\u2192]/g,'->').replace(/[\u00a0]/g,' ').normalize('NFC');
function plainCaption(step){
 const total=P.steps.filter(s=>s.kind==='flow').length;
 if(step.kind==='title')return {k:'Court presentation - title',m:caseName()||'Case graph',
  s:`${caseRef()?`Case reference: ${caseRef()} - `:''}${total} fund flow(s), shown in time order.${P.hiddenLeads?` ${P.hiddenLeads} heuristic-lead flow(s) hidden.`:''}${P.showLeads&&leadCount()?` Includes ${leadCount()} heuristic-lead flow(s), labelled LEAD.`:''}`};
 if(step.kind==='end')return {k:'End of presentation',m:`${total} fund flow(s) presented`,s:'Lead, not evidence. Labels and attributions are leads from their cited sources; corroborate before relying on them in court.'};
 const r=step.r;const amt=r.amt!=null?`${num(r.amt)} ${r.unit||''}`:'amount unknown';
 const gbp=r.gbp!=null?`  (approx. GBP ${Math.round(r.gbp).toLocaleString('en-GB')}${r.usd!=null?` / USD ${Math.round(r.usd).toLocaleString('en-GB')}`:''})`:'';
 return {k:`Step ${step.n} of ${total}  -  ${both(r.t)}${r.bridge?'  -  cross-chain bridge hop':''}`,lead:r.isLead?`LEAD - ${r.leadKind||'heuristic'} - not evidence`:'',
  m:`${r.sn||shortA(r.src)} -> ${r.tn||shortA(r.dst)}: ${amt}${gbp}`,
  s:`From: ${r.src}\nTo: ${r.dst}${r.tx?`\nTx: ${r.tx}`:''}${r.count>1?`   (${r.count} transfers grouped)`:''}`}}
window.ctPresentPDF=async function(){
 if(!P.on||P.pdfBusy)return;if(typeof MiniPDF==='undefined'){toast('PDF writer not loaded');return}
 P.pdfBusy=true;const btn=document.getElementById('pr-pdf');if(btn){btn.disabled=true;btn.textContent='Building PDF…'}
 const saved=P.i;const listWas=P.list;P.list=false;
 try{
  const PW=841.89,PH=595.28,M=32;
  const pdf=new MiniPDF({margin:M,footer:`ChainTrace court presentation handout${P.exhibit?` - Exhibit ${P.exhibit}`:''}${caseName()?` - ${caseName()}`:''} - Lead, not evidence`});
  pdf.PW=PW;pdf.PH=PH;
  for(let k=0;k<P.steps.length;k++){
   if(k>0)pdf.newPage();
   P.i=k;render();await new Promise(r=>setTimeout(r,650));
   // header line
   const pe=t=>pdfSafe(t).replace(/\\/g,'\\\\').replace(/\(/g,'\\(').replace(/\)/g,'\\)').replace(/[^\x20-\x7e\xa0-\xff]/g,'?');
   const exh=P.exhibit?`Exhibit ${P.exhibit}`:'Court presentation';
   pdf.cur.push(`BT /F2 13 Tf 0.55 0.38 0 rg ${M} ${(PH-M-4).toFixed(2)} Td (${pe(exh)}) Tj ET`);
   const cav='Lead, not evidence';pdf.cur.push(`BT /F2 10 Tf 0.70 0.15 0.25 rg ${(PW-M-95).toFixed(2)} ${(PH-M-2).toFixed(2)} Td (${cav}) Tj ET`);
   const nm=[caseName(),caseRef()].filter(Boolean).join(' - ');
   if(nm)pdf.cur.push(`BT /F1 10 Tf 0.25 0.28 0.36 rg ${(M+150).toFixed(2)} ${(PH-M-2).toFixed(2)} Td (${pe(nm).slice(0,90)}) Tj ET`);
   // caption block at the bottom
   const c=plainCaption(P.steps[k]);const capTop=M+22+(c.s?c.s.split('\n').length*14:0)+(c.lead?62:46);
   let y=capTop-4;
   const put=(t,f,sz,col,ind=0)=>{const lines=String(t).split('\n');for(const l of lines){y-=sz*1.3;pdf.cur.push(`BT /${f} ${sz} Tf ${col} rg ${(M+ind).toFixed(2)} ${y.toFixed(2)} Td (${pe(l)}) Tj ET`)}};
   put(c.k,'F1',10.5,'0.35 0.38 0.45');
   if(c.lead)put(c.lead,'F2',12,'0.62 0.42 0');
   put(c.m,'F2',17,'0.05 0.07 0.12');
   put(c.s,'F3',10.5,'0.12 0.14 0.2');
   // graph snapshot
   let png=null;try{png=cy.png({full:false,scale:2,bg:'#070a12'})}catch(e){}
   if(png){const j=await jpegOf(png);const top=PH-M-22,bot=capTop+8;const aw=PW-2*M,ah=top-bot;
    const sc=Math.min(aw/j.w,ah/j.h);const w=j.w*sc,h=j.h*sc;
    pdf.jpeg(j.url,M+(aw-w)/2,bot+(ah-h)/2,w,h,j.w,j.h)}
  }
  const blob=pdf.blob();const nm=('ChainTrace-presentation'+(P.exhibit?'-Exhibit-'+P.exhibit:'')+(caseName()?'-'+caseName():'')).replace(/[^A-Za-z0-9._-]+/g,'_').slice(0,90)+'.pdf';
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=nm;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),6000);
  window.CT_PRESENT_PDF={pages:pdf.pages.length,name:nm,size:blob.size};toast(`PDF handout: ${pdf.pages.length} page(s)`);
 }catch(e){toast('PDF handout failed: '+e.message);window.CT_PRESENT_PDF={error:String(e)}}
 finally{P.pdfBusy=false;P.i=saved;P.list=listWas;render();if(btn){btn.disabled=false;btn.textContent='⤓ PDF handout'}}
};
window.ctPresentFull=()=>{try{if(document.fullscreenElement)document.exitFullscreen();else document.documentElement.requestFullscreen()}catch(e){}};
document.addEventListener('keydown',ev=>{
 if(!P.on)return;const t=ev.target;if(t&&/input|textarea|select/i.test(t.tagName))return;
 if(['ArrowRight',' ','PageDown'].includes(ev.key)){ev.preventDefault();ctPresentGo(1)}
 else if(['ArrowLeft','PageUp'].includes(ev.key)){ev.preventDefault();ctPresentGo(-1)}
 else if(ev.key==='Home'){P.i=0;render()}else if(ev.key==='End'){P.i=P.steps.length-1;render()}
 else if(ev.key==='Escape'){ctPresent(false)}else if(ev.key==='f'||ev.key==='F'){ctPresentFull()}});
const nav=(performance.getEntriesByType('navigation')[0]||{}).name||location.href;const Q=new URL(nav).searchParams;
// Deep link ?present=1[&exhibit=]: start once the graph has loaded (deep-link lookup / trace / saved case finished and the
// element count has been stable for 1.2 s), instead of a fixed delay. Gives up after 120 s and starts with whatever is on the graph.
if(Q.get('present')==='1'){if(Q.get('exhibit')){P.exhibit=Q.get('exhibit').slice(0,30);P.exhibitFromUrl=true}
 const wantsGraph=!!(Q.get('q')||Q.get('case')||Q.get('addrs'));const t0=Date.now();let last=-1,stableAt=Date.now();
 const tick=()=>{let n=0,busy=false,restoringCase=false;
  try{n=cy.elements().length}catch(e){}
  try{busy=document.body.classList.contains('busy')}catch(e){}
  try{restoringCase=typeof restoring!=='undefined'&&restoring}catch(e){}
  if(n!==last){last=n;stableAt=Date.now()}
  const ready=typeof cy!=='undefined'&&!busy&&!restoringCase&&(!wantsGraph||n>0)&&Date.now()-stableAt>1200;
  if(ready||Date.now()-t0>120000){window.CT_PRESENT_DEEPLINK={waited_ms:Date.now()-t0,elements:n,timed_out:!ready};ctPresent(true);return}
  setTimeout(tick,250)};
 setTimeout(tick,300)}
})();
