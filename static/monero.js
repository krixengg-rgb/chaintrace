// ChainTrace v37: Monero exit flags. Two tiers, kept visually separate:
//  * confirmed - a deterministic cross-chain swap (THORChain / Maya / Chainflip indexer) whose output asset is XMR: "trail ends: converted to Monero";
//  * possible  - funds paid into a labelled instant swapper / inferred swapper deposit address: "possible Monero exit (lead)" (payout coin not visible on-chain).
// Leads, not evidence. Label sources are cited per flag.
(()=>{
const E=s=>typeof esc==='function'?esc(s):String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const css=document.createElement('style');css.textContent=`#mnm{position:fixed;inset:0;z-index:80;display:none;background:rgba(5,8,18,.62);backdrop-filter:blur(3px);overflow:auto;padding:24px 10px}
#mnm.on{display:block}#mnm>.card{max-width:860px;margin:0 auto;padding:18px}
#mnm .ban{font-size:11.5px;border:1px dashed rgba(246,201,69,.6);border-radius:9px;padding:6px 8px;background:rgba(246,201,69,.07);color:#ffe3a3;margin:8px 0}
#mnm .mf{border:1px solid var(--line);border-radius:11px;padding:9px 11px;margin-top:9px;font-size:12px;overflow-wrap:anywhere}
#mnm .mf.conf{border-color:rgba(255,77,109,.75);background:rgba(255,77,109,.06)}#mnm .mf.poss{border:1px dashed rgba(246,201,69,.6);background:rgba(246,201,69,.04)}
#mnm .mf .hd{display:flex;gap:7px;align-items:center;flex-wrap:wrap;font-weight:700;font-size:13px}
#mnm .mf .tag{font-size:10.5px;padding:1px 7px;border-radius:8px;border:1px solid currentColor}
#mnm .kv{display:grid;grid-template-columns:150px minmax(0,1fr);gap:2px 9px;margin-top:5px;font-size:11.5px}#mnm .kv>div:nth-child(odd){color:var(--mut)}
#mnm h4{margin:14px 0 2px;font-size:12.5px}#mnm ol{margin:3px 0 0 18px;padding:0;font-size:11.5px}
@media (max-width:700px){#mnm{padding:0}#mnm>.card{border-radius:0;min-height:100%;padding:14px 12px}#mnm .kv{grid-template-columns:minmax(0,1fr)}}`;document.head.appendChild(css);
const n6=v=>v==null?'–':(+v).toLocaleString(undefined,{maximumFractionDigits:6});
const money=(u,g)=>(u==null?'':'$'+(+u).toLocaleString(undefined,{maximumFractionDigits:2}))+(g==null?'':`${u==null?'':' · '}£${(+g).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2})}`);
const anchor=document.getElementById('lettersbtn')||document.getElementById('stmtbtn')||document.getElementById('xcbtn');
if(anchor){const b=document.createElement('button');b.className='btn';b.id='monerobtn';b.title='Monero exit flags: deterministic swaps to XMR and possible exits into instant swappers (leads, not evidence)';b.textContent='🕵 Monero exits';anchor.after(b);b.onclick=()=>ctMonero(true)}
function modal(){let m=document.getElementById('mnm');if(m)return m;m=document.createElement('div');m.id='mnm';
 m.innerHTML=`<div class="card glass"><h3>🕵 Monero exit flags<span class="sp"></span><button class="btn sm" onclick="ctMonero(false)">✕ Close</button></h3>
 <div class="ban"><b>Leads, not evidence.</b> <b>Confirmed</b> = a deterministic cross-chain swap whose output asset is XMR, as linked by the protocol's own indexer (THORChain / Maya / Chainflip).
 <b>Possible</b> = funds paid into a labelled instant swapper or an inferred swapper deposit address; the payout coin is known only to the service, so a conversion to Monero is possible, not shown.</div>
 <div id="mn_res"><div class="dim">Checking this case graph…</div></div></div>`;document.body.appendChild(m);return m}
window.ctMonero=function(open=true){const m=modal();m.classList.toggle('on',!!open);if(open)run()};
function srcH(s){if(!s)return'';const u=s.url?` <a target="_blank" rel="noopener" href="${E(s.url)}">source</a>`:'';return `${s.role?E(s.role)+': ':''}${E(s.name?s.name+' – ':'')}${E(s.src||'')}${u}`}
function flagH(f){const L=f.last_traceable||{},c=f.tier==='confirmed';
 const amt=`${n6(L.amount)} ${E(L.unit||'')}`+(money(L.usd,L.gbp)?` (${money(L.usd,L.gbp)})`:'');
 return `<div class="mf ${c?'conf':'poss'}" data-tier="${E(f.tier)}"><div class="hd">${c?'⛔':'⚠'} ${E(f.flag)} <span class="tag">${c?'deterministic':'heuristic · lead only'}</span><span class="dim" style="font-weight:400">${E(f.service||'')}${f.service_kind?' · '+E(f.service_kind):''}</span></div>
 <div class="kv"><div>Service / route</div><div>${E(f.service||'–')}${f.service_closed?` <span class="dim">(${E(f.service_closed)})</span>`:''}</div>
 <div>Basis</div><div>${E(f.basis||'')}</div>
 <div>Last traceable point</div><div><span style="font-family:var(--mono,monospace)">${E(L.address||'–')}</span>${L.chain?` <span class="dim">(${E(L.chain)})</span>`:''}${L.from?`<br><span class="dim">paid by</span> <span style="font-family:var(--mono,monospace)">${E(L.from)}</span>`:''}</div>
 <div>Transaction</div><div style="font-family:var(--mono,monospace)">${E(L.tx||'–')}</div>
 <div>Amount in</div><div>${amt}</div>
 <div>Time</div><div>${E(L.time_utc||'time not in graph')}${L.time_uk?` · ${E(L.time_uk)}`:''}</div>
 ${c&&f.xmr_output?`<div>XMR output</div><div>${f.xmr_output.amount!=null?n6(f.xmr_output.amount)+' XMR · ':''}<span style="font-family:var(--mono,monospace)">${E(f.xmr_output.address||'–')}</span><div class="dim">${E(f.xmr_output.note||'')}</div></div>`:''}
 ${!c&&f.xmr_support_source?`<div>Service lists XMR</div><div>${f.xmr_supported===true?'yes':f.xmr_supported===false?'no':'not verified'} – ${srcH(f.xmr_support_source)}</div>`:''}
 ${f.sweep?`<div>Swept to</div><div>${E(f.sweep.to)} <span class="dim">(${n6(f.sweep.amount)} ${E(f.sweep.unit||'')}, ${E(f.sweep.time_utc||'')})</span></div>`:''}
 ${(f.competing_payout_leads||[]).length?`<div>Competing payout leads</div><div>${f.competing_payout_leads.map(x=>`${E(x.service||'')} → ${n6(x.amount)} ${E(x.unit||'')} on ${E(x.chain||'')} to ${E(x.address||'')} (conf ${Math.round((x.confidence||0)*100)}%)`).join('<br>')}</div>`:''}
 <div>Label source(s)</div><div>${(f.sources||[]).map(srcH).join('<br>')||'–'}</div></div>
 <div style="margin-top:6px"><b style="font-size:11.5px">Suggested next steps</b><ol>${(f.next_steps||[]).map(x=>`<li>${E(x)}</li>`).join('')}</ol></div>
 <div class="dim" style="font-size:11px;margin-top:5px">${E(f.lead||'')}</div>
 <div style="margin-top:6px"><button class="btn sm" onclick="ctMoneroFocus(${JSON.stringify(String(f.node||'')).replace(/"/g,'&quot;')})">◎ Show on graph</button></div></div>`}
async function run(){const res=document.getElementById('mn_res');res.innerHTML='<div class="dim">Checking this case graph…</div>';
 try{const pl=ctReportPayload({ref:'',investigator:'',marking:'',notes:'',img:false,noise:false});
  const r=await fetch('/api/monero',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({nodes:pl.nodes,edges:pl.edges,trace:pl.trace||null})});
  const j=await r.json();if(!r.ok)throw new Error(j.detail||('HTTP '+r.status));window.CT_LAST_MONERO=j;
  const C=j.flags.filter(f=>f.tier==='confirmed'),P=j.flags.filter(f=>f.tier==='possible');mark(j.flags);
  res.innerHTML=`<h4>Confirmed: output asset XMR (${C.length})</h4>${C.length?C.map(flagH).join(''):`<div class="dim" style="font-size:12px">None in this graph. ${j.thorchain_xmr?`THORChain native XMR swaps: ${E(j.thorchain_xmr.status)} (<a target="_blank" rel="noopener" href="${E(j.thorchain_xmr.url)}">status page</a>).`:''}</div>`}
  <h4>Possible Monero exit: paid into an instant swapper (${P.length})</h4>${P.length?P.map(flagH).join(''):'<div class="dim" style="font-size:12px">No payments into labelled instant swappers in this graph.</div>'}
  <div class="dim" style="font-size:11px;margin-top:10px">${E(j.caveat||'')}${j.xmr_only_note?' '+E(j.xmr_only_note):''}</div>
  ${(j.errors||[]).map(e=>`<div class="warnbox">${E(e)}</div>`).join('')}`;
  if(typeof ctAudit==='function')try{ctAudit('monero.flags',{confirmed:C.length,possible:P.length})}catch(e){}
 }catch(e){res.innerHTML=`<div class="warnbox">Monero exit check failed: ${E(e.message)}</div>`}}
function mark(flags){if(typeof cy==='undefined')return;cy.batch(()=>{cy.elements().removeData('mnconf');cy.elements().removeData('mnposs');
 for(const f of flags){const k=f.tier==='confirmed'?'mnconf':'mnposs';const n=cy.getElementById(String(f.node||''));if(n.length)n.data(k,1);
  if(f.edge){const e=cy.getElementById(f.edge[0]+'>'+f.edge[1]+(f.edge[2]||''));if(e.length)e.data(k,1)}}})}
window.ctMoneroFocus=function(id){if(typeof cy==='undefined')return;const n=cy.getElementById(id);if(!n.length){toast('Node not on the graph');return}cy.elements().unselect();n.select();cy.animate({fit:{eles:n.closedNeighborhood(),padding:90}},{duration:400});ctMonero(false)};
if(typeof cy!=='undefined')cy.style().selector('node[?mnconf]').style({'border-width':5,'border-color':'#ff4d6d','border-style':'double'})
 .selector('node[?mnposs]').style({'border-width':4,'border-color':'#f6c945','border-style':'dashed'})
 .selector('edge[?mnconf]').style({'line-color':'#ff4d6d','target-arrow-color':'#ff4d6d','width':4})
 .selector('edge[?mnposs]').style({'line-color':'#f6c945','target-arrow-color':'#f6c945','line-style':'dashed'}).update();
const nav=(performance.getEntriesByType('navigation')[0]||{}).name||location.href;if(new URL(nav).searchParams.get('monero')==='1')setTimeout(()=>ctMonero(true),1500);
})();
