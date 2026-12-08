// ChainTrace v38: NFT and token approval / drainer tracing for one EVM address.
// Lists approvals granted (ERC-20/721 Approval, ApprovalForAll, Permit2 Permit), assets moved out by transactions the owner did not send,
// NFT transfers out, outgoing splits from the recipient (possible drainer fee split) and drainer flags from documented public sources.
// Leads, not evidence.
(()=>{
const E=s=>typeof esc==='function'?esc(s):String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const css=document.createElement('style');css.textContent=`#apm{position:fixed;inset:0;z-index:80;display:none;background:rgba(5,8,18,.62);backdrop-filter:blur(3px);overflow:auto;padding:24px 10px}
#apm.on{display:block}#apm>.card{max-width:1180px;margin:0 auto;padding:18px}
#apm .ban{font-size:11.5px;border:1px dashed rgba(246,201,69,.6);border-radius:9px;padding:6px 8px;background:rgba(246,201,69,.07);color:#ffe3a3;margin:8px 0}
#apm .doc{font-size:12px;border:1px solid rgba(255,77,109,.6);border-radius:9px;padding:7px 9px;background:rgba(255,77,109,.06);margin:8px 0}
#apm table{width:100%;border-collapse:collapse;font-size:11px;margin-top:4px}#apm th,#apm td{border-bottom:1px solid var(--line);padding:4px 5px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
#apm th{color:var(--mut);font-weight:600}#apm td.m{font-family:var(--mono,monospace);font-size:10.5px}
#apm tr.dr td{background:rgba(255,77,109,.07)}#apm h4{margin:14px 0 2px;font-size:12.5px}
#apm .tw{overflow-x:auto}#apm .pill{font-size:10px;padding:1px 6px;border-radius:8px;border:1px solid currentColor;white-space:nowrap}
#apm .row2{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:6px}
#apm .doc,#apm .ban,#apm .doc a{overflow-wrap:anywhere}#apm .doc{word-break:break-word}
@media (max-width:700px){#apm table{min-width:860px}#apm .tw{-webkit-overflow-scrolling:touch}#apm{padding:0}#apm>.card{border-radius:0;min-height:100%;padding:14px 12px}}`;document.head.appendChild(css);
const anchor=document.getElementById('monerobtn')||document.getElementById('lettersbtn')||document.getElementById('stmtbtn');
if(anchor){const b=document.createElement('button');b.className='btn';b.id='approvalsbtn';b.title='NFT and token approval / drainer tracing for an EVM address (leads, not evidence)';b.textContent='🧾 Approvals';anchor.after(b);b.onclick=()=>ctApprovals(true)}
const n6=v=>v==null?'–':(+v).toLocaleString(undefined,{maximumFractionDigits:6});
const ex=(c,h,k)=>{const b=(typeof CH!=='undefined'&&CH[c]||{})[k==='tx'?'tx':'ad'];return b&&h?`<a target="_blank" rel="noopener" href="${b}${E(h)}">${E(h)}</a>`:E(h||'–')};
function modal(){let m=document.getElementById('apm');if(m)return m;m=document.createElement('div');m.id='apm';
 m.innerHTML=`<div class="card glass"><h3>🧾 NFT &amp; token approvals / drainer tracing<span class="sp"></span><button class="btn sm" onclick="ctApprovals(false)">✕ Close</button></h3>
 <div class="ban"><b>Leads, not evidence.</b> Approvals the address granted (ERC-20 / ERC-721 <i>Approval</i>, ERC-721 / ERC-1155 <i>ApprovalForAll</i>, Permit2 <i>Permit</i>), assets moved out by a transaction the owner did not send (using an earlier approval), NFT transfers out, and outgoing splits from the receiving address (possible drainer fee split). Drainer flags only from documented public sources (ScamSniffer blacklist, Etherscan-derived phishing labels, public drainer reports), each with its source.</div>
 <div class="row2"><input id="ap_q" placeholder="EVM address (victim)" style="flex:1;min-width:220px;background:rgba(0,0,0,.25);border:1px solid var(--line);border-radius:8px;padding:6px 8px;color:var(--txt);font:inherit;font-size:12px">
  <select id="ap_chain" style="background:rgba(0,0,0,.25);border:1px solid var(--line);border-radius:8px;padding:6px;color:var(--txt)"><option value="eth">Ethereum</option><option value="bsc">BNB Smart Chain</option><option value="arb">Arbitrum</option><option value="base">Base</option><option value="polygon">Polygon</option><option value="op">OP</option></select>
  <button class="btn primary" onclick="ctApprovalsRun()">Check approvals</button></div>
 <div id="ap_res" style="margin-top:8px"></div></div>`;document.body.appendChild(m);return m}
function guessAddr(){try{const c=typeof cur!=='undefined'&&cur;if(c&&c.address&&/^0x[0-9a-fA-F]{40}$/.test(c.address))return [c.address,c.chain||'eth'];
 const q=typeof curCase!=='undefined'&&curCase&&curCase.query;if(q&&/^0x[0-9a-fA-F]{40}$/.test(q))return [q,'eth']}catch(e){}return ['','eth']}
window.ctApprovals=function(open=true){const m=modal();m.classList.toggle('on',!!open);
 if(open&&!document.getElementById('ap_q').value){const [a,c]=guessAddr();document.getElementById('ap_q').value=a;if([...document.getElementById('ap_chain').options].some(o=>o.value===c))document.getElementById('ap_chain').value=c}};
const flagsH=fl=>(fl||[]).map(f=>`<span class="pill" style="color:#ff8fa3">⚠ ${E(f.name)}</span> <span class="dim">${f.url?`<a target="_blank" rel="noopener" href="${E(f.url)}">source</a>`:E(f.src||'')}</span>`).join('<br>');
function drainsH(j){const c=j.chain,D=(j.drains||[]).filter(d=>d.category!=='spam'),S=(j.drains||[]).filter(d=>d.category==='spam');
 let h=`<h4>Assets moved out by a transaction the owner did not send (${D.length})</h4>`;
 h+=D.length?`<div class="tw"><table><tr><th>Asset</th><th>Time (UTC / UK)</th><th>Moved to</th><th>Transaction · sender</th><th>Approval used</th><th>Drainer flags</th></tr>${D.map(d=>{const ap=d.approval;
  return `<tr class="${d.category==='documented_drainer'?'dr':''}"><td>${E(d.standard)}<br>${E(d.token_symbol||'')}${d.token_id?' #'+E(d.token_id):''}${d.standard==='ERC-20'&&d.amount!=null?'<br>'+n6(d.amount):''}</td>
  <td>${E(d.time_utc||'–')}<br><span class="dim">${E(d.time_uk||'')}</span></td><td class="m">${ex(c,d.to)}</td>
  <td class="m">${ex(c,d.tx,'tx')}<br><span class="dim">sender</span> ${ex(c,d.tx_sender)}</td>
  <td>${ap?`${E(ap.kind)}<br><span class="m">spender/operator ${ex(c,ap.spender)}</span><br><span class="dim">${E(ap.time_utc||'')}${d.approval_delay_s!=null?' · '+Math.round(d.approval_delay_s)+' s before the transfer':''}</span>`:'<span class="dim">no earlier approval found in coverage</span>'}</td>
  <td>${flagsH(d.drainer_flags)||'<span class="dim">–</span>'}<div class="dim" style="font-size:10.5px">${E(d.flag||'')}</div></td></tr>`}).join('')}</table></div>`:'<div class="dim" style="font-size:12px">None found in the coverage below.</div>';
 if(S.length)h+=`<details style="margin-top:6px;font-size:11.5px"><summary class="dim">Zero-value, spam or look-alike token transfers sent by other addresses (${S.length}) – likely address poisoning, kept separate</summary><div class="tw"><table><tr><th>Token</th><th>Time (UTC)</th><th>To</th><th>Transaction · sender</th></tr>${S.map(d=>`<tr><td>${E(d.token_symbol||'')}</td><td>${E(d.time_utc||'–')}</td><td class="m">${ex(c,d.to)}</td><td class="m">${ex(c,d.tx,'tx')} · ${ex(c,d.tx_sender)}</td></tr>`).join('')}</table></div></details>`;
 return h}
function apprH(j){const c=j.chain,A=j.approvals||[];
 return `<h4>Approvals granted by the address (${A.length})</h4>`+(A.length?`<div class="tw"><table><tr><th>Type</th><th>Token / NFT contract</th><th>Spender / operator</th><th>Amount / scope</th><th>Time (UTC / UK)</th><th>Transaction</th><th>Spender label</th></tr>${A.slice().reverse().map(a=>`<tr${(a.drainer_flags||[]).length?' class="dr"':''}><td>${E(a.kind)}${a.revoked?' <span class="dim">(revoked / zero)</span>':''}</td>
  <td>${E(a.token_symbol||'')}<br><span class="m">${ex(c,a.token)}</span></td><td class="m">${ex(c,a.spender)}</td>
  <td>${a.unlimited?'unlimited':a.kind==='ApprovalForAll'?(a.approved?'approved for all':'revoked'):a.token_id?'token #'+E(a.token_id):(a.amount!=null?n6(a.amount):'–')}</td>
  <td>${E(a.time_utc||'–')}<br><span class="dim">${E(a.time_uk||'')}</span></td><td class="m">${ex(c,a.tx,'tx')}</td>
  <td>${flagsH(a.drainer_flags)||(a.known_protocol?`<span class="dim">${E(a.known_protocol)}</span>`:'<span class="dim">–</span>')}</td></tr>`).join('')}</table></div>`:'<div class="dim" style="font-size:12px">No approvals found in the coverage below.</div>')}
function splitsH(j){const S=j.fee_splits||[];if(!S.length)return '';
 return `<h4>Outgoing splits from the receiving address (possible drainer fee split – lead)</h4>`+S.map(s=>`<div class="tw"><table><tr><th colspan="4">From <span class="m">${ex(j.chain,s.from)}</span> · ${E(s.unit)} · total ${n6(s.total)}${s.spoofed_token_transfers_dropped?` · <span class="dim">${s.spoofed_token_transfers_dropped} spoofed-token transfer(s) dropped</span>`:''}</th></tr><tr><th>Recipient</th><th>Amount</th><th>Share</th><th>Label</th></tr>
 ${s.parts.map(p=>`<tr><td class="m">${ex(j.chain,p.address)}</td><td>${n6(p.amount)} ${E(s.unit)}</td><td>${p.share!=null?(p.share*100).toFixed(1)+'%':'–'}</td><td>${flagsH(p.drainer_flags)||(p.known_protocol?`<span class="dim">${E(p.known_protocol)}</span>`:'<span class="dim">–</span>')}</td></tr>`).join('')}</table></div><div class="dim" style="font-size:11px">${E(s.note||'')}</div>`).join('')}
window.ctApprovalsRun=async function(addr,chain){const res=document.getElementById('ap_res');const q=(addr||document.getElementById('ap_q').value||'').trim();const c=chain||document.getElementById('ap_chain').value;
 if(!/^0x[0-9a-fA-F]{40}$/.test(q)){res.innerHTML='<div class="warnbox">Enter an EVM address (0x…).</div>';return}
 document.getElementById('ap_q').value=q;res.innerHTML='<div class="dim">Reading approval and transfer logs (can take up to ~2 minutes on a busy address)…</div>';
 try{const r=await fetch('/api/approvals?q='+encodeURIComponent(q)+'&chain='+encodeURIComponent(c));const j=await r.json();if(!r.ok)throw new Error(j.detail||('HTTP '+r.status));
  window.CT_LAST_APPROVALS=j;const k=j.counts||{};
  res.innerHTML=`${(j.documented_cases||[]).map(d=>`<div class="doc"><b>Documented public report:</b> ${E(d.what)} <span class="dim">Source: ${E(d.src)} · <a target="_blank" rel="noopener" href="${E(d.url)}">link</a></span></div>`).join('')}
  <div style="font-size:12px"><b>${k.approvals||0}</b> approval event(s) · <b>${(k.drain_categories||{}).documented_drainer||0}</b> outgoing transfer(s) involving a documented drainer address · <b>${(k.drain_categories||{}).third_party||0}</b> other third-party outgoing transfer(s) · <b>${k.nft_out||0}</b> NFT transfer(s) out · <b>${k.fee_splits||0}</b> outgoing split(s)</div>
  ${drainsH(j)}${splitsH(j)}${apprH(j)}
  <div class="row2"><button class="btn" onclick="ctApprovalsAdd()">+ Add approvals / drains to graph</button><span class="dim" style="font-size:11px">PDF report: the approvals section is included once results are loaded here.</span></div>
  <div class="dim" style="font-size:11px;margin-top:6px">Coverage: ${E(j.coverage||'–')}. ${(j.notes||[]).map(E).join(' ')}</div>`;
  if(typeof ctAudit==='function')try{ctAudit('approvals.check',{address:q,chain:c,approvals:k.approvals,drains:k.drains})}catch(e){}
 }catch(e){res.innerHTML=`<div class="warnbox">Approval tracing failed: ${E(e.message)}</div>`}};
window.ctApprovalsAdd=function(){const j=window.CT_LAST_APPROVALS;if(!j||!j.graph)return;add(JSON.parse(JSON.stringify(j.graph)),null);
 toast('Approval (dotted) and drain edges added to the graph');if(typeof ctAudit==='function')try{ctAudit('approvals.added',{address:j.address})}catch(e){}};
if(typeof cy!=='undefined')cy.style().selector('edge[?appr]').style({'line-style':'dotted','line-color':'#c792ea','target-arrow-color':'#c792ea',color:'#e0c3f7'})
 .selector('edge[?drain]').style({'line-color':'#ff4d6d','target-arrow-color':'#ff4d6d',color:'#ffb3c1','width':3.5}).update();
const _addA=window.add;window.add=function(d,focus){_addA(d,focus);
 try{cy.batch(()=>{
  for(const e of d.edges||[]){
   if(!e.approval&&!e.drain)continue;
   const x=cy.getElementById(e.source+'>'+e.target+(e.unit||''));if(!x.length)continue;
   if(e.approval){const i=e.approval_info||{};x.data('appr',1);x.data('lbl',`🔏 ${i.kind||'approval'}${i.token_symbol?' · '+i.token_symbol:''}${i.unlimited?' · unlimited':''}${i.drainer?' · documented drainer':''}`)}
   if(e.drain){const i=e.drain_info||{};x.data('drain',1);x.data('lbl',`🚨 drained ${e.unit||''}${i.drainer?' · documented drainer':''}`)}
  }
 })}catch(err){}};
const _rpA=window.ctReportPayload;if(typeof _rpA==='function')window.ctReportPayload=function(meta){const pl=_rpA.apply(this,arguments);const j=window.CT_LAST_APPROVALS;if(j){const {graph,...rest}=j;pl.approvals=rest}return pl};
const nav=(performance.getEntriesByType('navigation')[0]||{}).name||location.href;const P=new URL(nav).searchParams;
if(P.get('approvals')){const v=P.get('approvals');setTimeout(()=>{ctApprovals(true);if(/^0x[0-9a-fA-F]{40}$/.test(v))ctApprovalsRun(v,P.get('chain')||'eth')},1500)}
})();
