// ChainTrace v36: DRAFT exchange freeze / preservation request letters (DOCX + PDF per exchange). The app only generates files; nothing is sent.
// Officer details are kept in this browser (localStorage ct_letters) and sent only with the request that builds the drafts.
(()=>{
const E=s=>typeof esc==='function'?esc(s):String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const css=document.createElement('style');css.textContent=`#ltm{position:fixed;inset:0;z-index:80;display:none;background:rgba(5,8,18,.62);backdrop-filter:blur(3px);overflow:auto;padding:24px 10px}
#ltm.on{display:block}#ltm>.card{max-width:760px;margin:0 auto;padding:18px}#ltm .draft{font-size:15px;font-weight:800;color:#ff8fa3;border:2px solid #ff5c7a;border-radius:10px;padding:8px;text-align:center;background:rgba(255,92,122,.08);letter-spacing:.03em}
#ltm .ban{font-size:11.5px;border:1px dashed rgba(246,201,69,.6);border-radius:9px;padding:6px 8px;background:rgba(246,201,69,.07);color:#ffe3a3;margin:8px 0}
#ltm .g2{display:grid;grid-template-columns:1fr 1fr;gap:8px 12px}#ltm label{display:flex;flex-direction:column;gap:3px;font-size:11.5px;color:var(--mut);min-width:0}
#ltm input,#ltm textarea{width:100%;box-sizing:border-box;background:rgba(0,0,0,.25);border:1px solid var(--line);border-radius:8px;padding:6px 8px;color:var(--txt);outline:0;font:inherit;font-size:12.5px}
#ltm .acts{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}#ltm code{font-size:10.5px;word-break:break-all}
@media (max-width:700px){#ltm{padding:0}#ltm>.card{border-radius:0;min-height:100%;padding:14px 12px}#ltm .g2{grid-template-columns:1fr}}
#ltm .ex{font-size:12px;margin:6px 0}`;document.head.appendChild(css);
const F=[['case_ref','Case / crime reference',''],['rf_ref','Report Fraud / Action Fraud reference',''],['officer','Officer (name, rank / role, collar or warrant number)',''],
 ['force','Force / organisation',''],['contact','Officer contact details (official email, phone)',''],['date','Date of letter','dd/mm/yyyy']];
const get=()=>{try{return JSON.parse(localStorage.ct_letters||'{}')}catch(e){return{}}};
window.ctLetters=function(open=true){let m=document.getElementById('ltm');
 if(!m){m=document.createElement('div');m.id='ltm';const v=get(),of=(typeof ctOfficer==='function'?ctOfficer():{});
  const val=k=>v[k]??({officer:[of.officer_rank,of.officer_name,of.officer_number].filter(Boolean).join(' '),force:of.force,case_ref:of.crime_ref}[k]||'');
  m.innerHTML=`<div class="card glass"><h3>✉ Exchange freeze / preservation letters (draft)<span class="sp"></span><button class="btn sm" onclick="ctLetters(false)">✕ Close</button></h3>
  <div class="draft">DRAFT – CHECK BEFORE SENDING</div>
  <div class="ban">One draft letter per exchange found in this case's exchange-deposit / production-order data, asking the exchange to <b>preserve records</b> and <b>consider a voluntary freeze</b>, pending a formal production order or other legal process. It is a request for voluntary cooperation: not legal advice and no claim of legal compulsion; the legal-basis wording is left as a placeholder. The exchange's law-enforcement contact is filled in only where already verified (Binance, Coinbase, Kraken); otherwise a placeholder is left. ChainTrace only generates files and never sends anything.</div>
  <div class="g2">${F.map(([k,l,p])=>`<label>${E(l)}<input id="lt_${k}" value="${E(val(k))}" placeholder="${E(p)}"></label>`).join('')}</div>
  <label style="margin-top:8px">Background (optional short factual summary)<textarea id="lt_facts" rows="2">${E(v.facts||'')}</textarea></label>
  <div class="acts"><button class="btn primary" id="lt_zip" onclick="ctLettersGo('zip')">⬇ All letters: DOCX + PDF (.zip)</button><button class="btn" onclick="ctLettersPreview()">Preview exchanges found</button></div>
  <div id="lt_res" style="margin-top:8px;font-size:12px"></div></div>`;document.body.appendChild(m)}
 m.classList.toggle('on',!!open)};
function payload(){const L={};for(const [k] of F)L[k]=document.getElementById('lt_'+k).value.trim();L.facts=document.getElementById('lt_facts').value.trim();
 localStorage.ct_letters=JSON.stringify(L);
 const rm=(typeof curCase!=='undefined'&&curCase&&curCase.report_meta)||{};
 const pl=ctReportPayload({ref:rm.ref||'',investigator:'',marking:'',notes:'',img:false,noise:false});pl.meta=pl.meta||{};pl.meta.letters=L;return pl}
window.ctLettersPreview=async function(){const res=document.getElementById('lt_res');res.textContent='Looking for exchange deposit addresses in this case…';
 try{const pl=payload();const r=await fetch('/api/prodorder',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({nodes:pl.nodes,edges:pl.edges,case:pl.case||{}})});
  const j=await r.json();const g=j.groups||[];
  res.innerHTML=g.length?`<div class="ex">Exchanges found: ${g.map(x=>`<b>${E(x.exchange)}</b> (${x.addresses} address(es)${x.contact?'':' – no verified LE contact, placeholder left'})`).join(', ')}</div>`:'<div class="warnbox">No exchange deposit addresses found in this case graph.</div>';
 }catch(e){res.innerHTML=`<div class="warnbox">Preview failed: ${E(e.message)}</div>`}};
window.ctLettersGo=async function(fmt){const res=document.getElementById('lt_res');res.textContent='Building the draft letters…';
 try{const pl=payload();
  const r=await fetch('/api/letters?fmt='+fmt,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(pl)});
  if(!r.ok){let d='';try{d=(await r.json()).detail}catch(e){}throw new Error(d||('HTTP '+r.status))}
  const b=await r.blob();const cd=r.headers.get('Content-Disposition')||'';const nm=(cd.match(/filename="([^"]+)"/)||[])[1]||('DRAFT_letters.'+fmt);
  const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download=nm;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),6000);
  const H=k=>r.headers.get(k)||'';let ex=[];try{ex=JSON.parse(H('X-Letter-Exchanges')||'[]')}catch(e){}
  window.CT_LAST_LETTERS={fmt,name:nm,size:b.size,sha:H('X-Letters-SHA256'),exchanges:ex,audit:H('X-Audit-Head')};
  res.innerHTML=`✅ <b>${E(nm)}</b><br>Letters for: ${ex.map(E).join(', ')}<br>File SHA-256 <code>${E(H('X-Letters-SHA256'))}</code>${H('X-Audit-Head')?`<br>Audit-log head hash cited <code>${E(H('X-Audit-Head'))}</code>`:''}<div class="dim">DRAFT – check before sending. Nothing has been sent.</div>`;
  if(typeof ctAudit==='function')try{ctAudit('letters.draft',{exchanges:ex.length,sha256:H('X-Letters-SHA256').slice(0,16)})}catch(e){}}
 catch(e){res.innerHTML=`<div class="warnbox">Letter drafts failed: ${E(e.message)}</div>`}};
const anchor=document.getElementById('stmtbtn')||document.getElementById('xcbtn');if(anchor){const b=document.createElement('button');b.className='btn';b.id='lettersbtn';b.title='DRAFT exchange freeze / preservation request letters (DOCX / PDF per exchange)';b.textContent='✉ Letters';b.onclick=()=>ctLetters(true);anchor.after(b)}
const nav=(performance.getEntriesByType('navigation')[0]||{}).name||location.href;if(new URL(nav).searchParams.get('letters')==='1')setTimeout(()=>ctLetters(true),300);
})();
