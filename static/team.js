// ChainTrace v39 item 5: multi-user team cases with logins (server-side team cases, membership, roles, user-attributed audit).
// Sign-in is the browser's Basic-auth prompt: the bootstrap admin (CHAINTRACE_USER / CHAINTRACE_PASSWORD) or a team user created by an admin.
(()=>{
const E=s=>typeof esc==='function'?esc(s):String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const css=document.createElement('style');css.textContent=`#tmm{position:fixed;inset:0;z-index:80;display:none;background:rgba(5,8,18,.62);backdrop-filter:blur(3px);overflow:auto;padding:24px 10px}
#tmm.on{display:block}#tmm>.card{max-width:1040px;margin:0 auto;padding:18px}
#tmm .ban{font-size:12px;border:1px solid rgba(255,77,109,.6);border-radius:9px;padding:7px 9px;background:rgba(255,77,109,.07);color:#ffc2cd;margin:8px 0}
#tmm .ok{font-size:12px;border:1px solid rgba(80,220,160,.5);border-radius:9px;padding:6px 9px;background:rgba(80,220,160,.06);margin:8px 0}
#tmm table{width:100%;border-collapse:collapse;font-size:11.5px;margin-top:4px}#tmm th,#tmm td{border-bottom:1px solid var(--line);padding:4px 5px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
#tmm th{color:var(--mut);font-weight:600}#tmm h4{margin:14px 0 2px;font-size:12.5px}
#tmm .row2{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:6px}#tmm input,#tmm select{background:rgba(0,0,0,.25);border:1px solid var(--line);border-radius:8px;padding:5px 7px;color:var(--txt);font:inherit;font-size:12px}
#tmm .tabs button.on{outline:2px solid rgba(140,170,255,.6)}#tmm .tw{overflow-x:auto}
#tm-banner{font-size:11.5px;border:1px dashed rgba(255,77,109,.6);border-radius:8px;padding:6px 8px;margin:6px 0;color:#ffc2cd}
#tmchip{font-size:11px}
@media (max-width:700px){#tmm table{min-width:680px}#tmm .tw{-webkit-overflow-scrolling:touch}#tmm{padding:0}#tmm>.card{border-radius:0;min-height:100%;padding:14px 12px}}`;document.head.appendChild(css);
const anchor=document.getElementById('approvalsbtn')||document.getElementById('monerobtn')||document.getElementById('lettersbtn');
if(anchor){const b=document.createElement('button');b.className='btn';b.id='teambtn';b.title='Team cases shared on the server, with a login per investigator';b.textContent='👥 Team';anchor.after(b);b.onclick=()=>ctTeam(true)}
const dt=t=>t?new Date(t*1000).toLocaleString():'–';
const api=async(path,opt={})=>{const r=await fetch('/api/team'+path,{headers:{'Content-Type':'application/json'},...opt});let j=null;try{j=await r.json()}catch(e){}
 if(!r.ok){const d=j&&j.detail;const err=new Error(typeof d==='string'?d:(d&&d.message)||('HTTP '+r.status));err.status=r.status;err.detail=d;throw err}return j};
window.CT_TEAM={me:null,open:null,tab:'cases'};   // open = {id, version, my_role, name} of the team case loaded in the graph
function modal(){let m=document.getElementById('tmm');if(m)return m;m=document.createElement('div');m.id='tmm';
 m.innerHTML=`<div class="card glass"><h3>👥 Team cases<span class="sp"></span><span id="tm_who" class="dim" style="font-size:12px"></span> <button class="btn sm" onclick="ctTeam(false)">✕ Close</button></h3>
 <div id="tm_store"></div><div class="row2 tabs"><button class="btn sm on" data-tab="cases" onclick="ctTeamTab('cases')">Team cases</button>
 <button class="btn sm" data-tab="users" id="tm_tab_users" onclick="ctTeamTab('users')">Users</button><button class="btn sm" data-tab="audit" onclick="ctTeamTab('audit')">Audit log</button></div>
 <div id="tm_body" style="margin-top:6px"></div></div>`;document.body.appendChild(m);return m}
window.ctTeam=async function(open=true){const m=modal();m.classList.toggle('on',!!open);if(open)await refresh()};
window.ctTeamTab=function(t){CT_TEAM.tab=t;document.querySelectorAll('#tmm .tabs button').forEach(b=>b.classList.toggle('on',b.dataset.tab===t));refresh()};
async function refresh(){
 try{CT_TEAM.me=await api('/me')}catch(e){document.getElementById('tm_body').innerHTML=`<div class="ban">Team service unavailable: ${E(e.message)}</div>`;return}
 const me=CT_TEAM.me;document.getElementById('tm_who').textContent=`signed in as ${me.username} (${me.role}${me.bootstrap?', bootstrap admin':''})`;
 document.getElementById('tm_store').innerHTML=me.ephemeral?`<div class="ban" id="tm_eph"><b>Data lost on restart:</b> ${E(me.note)}</div>`:`<div class="ok">${E(me.note)}</div>`;
 document.getElementById('tm_tab_users').style.display=me.role==='admin'?'':'none';
 drawerBanner(me);
 if(CT_TEAM.tab==='users'&&me.role==='admin')return usersTab();
 if(CT_TEAM.tab==='audit')return auditTab();
 return casesTab()}
function drawerBanner(me){const d=document.getElementById('caselist');if(!d||!me.ephemeral)return;let b=document.getElementById('tm-banner');
 if(!b){b=document.createElement('div');b.id='tm-banner';d.parentNode.insertBefore(b,d)}
 b.innerHTML='<b>Team data lost on restart:</b> team users, team cases and the team audit log are in SQLite on this server\'s disk, which is wiped on every restart or redeploy (Render free tier). Set DATABASE_URL to Postgres to keep them.'}
async function casesTab(){const body=document.getElementById('tm_body');const me=CT_TEAM.me;
 let j;try{j=await api('/cases')}catch(e){body.innerHTML=`<div class="ban">${E(e.message)}</div>`;return}
 const o=CT_TEAM.open;const canCreate=me.role!=='viewer';
 let h=`<div class="row2">${canCreate?`<button class="btn sm pri" onclick="ctTeamUpload()">⬆ Upload the open case to the team</button>`:''}
 ${o?`<span class="dim" id="tmchip">Loaded team case: <b>${E(o.name)}</b> · version ${o.version} · your case role: ${E(o.my_role)}</span>
 ${o.my_role!=='viewer'&&me.role!=='viewer'?`<button class="btn sm" onclick="ctTeamSave()">💾 Save changes to team case</button>`:''}<button class="btn sm" onclick="ctTeamDetach()">Detach</button>`:''}</div>`;
 h+=`<h4>Team cases shared with you (${j.cases.length})</h4>`;
 h+=j.cases.length?`<div class="tw"><table><tr><th>Name</th><th>Updated</th><th>By</th><th>Version</th><th>Members</th><th>Your role</th><th></th></tr>${j.cases.map(c=>`<tr><td>${E(c.name)}</td><td>${dt(c.updated)}</td><td>${E(c.updated_by||'')}</td><td>${c.version}</td>
 <td>${(c.members||[]).map(m=>`${E(m.username)} <span class="dim">(${E(m.role)})</span>`).join('<br>')}</td><td>${E(c.my_role||'')}</td>
 <td><button class="btn sm" onclick="ctTeamOpen('${E(c.id)}')">Open</button> ${c.my_role==='owner'?`<button class="btn sm" onclick="ctTeamMembers('${E(c.id)}')">Members</button> <button class="btn sm danger" onclick="ctTeamDelete('${E(c.id)}')">Delete</button>`:''}</td></tr>`).join('')}</table></div>`
 :'<div class="dim" style="font-size:12px">No team cases yet.</div>';
 h+='<div id="tm_members"></div>';body.innerHTML=h}
function currentCaseCopy(){try{if(typeof persist==='function'&&curCase)Object.assign(curCase,snapshot(),{updated:Date.now()})}catch(e){}
 if(typeof curCase==='undefined'||!curCase)return null;const c=JSON.parse(JSON.stringify(curCase));delete c.team;return c}
window.ctTeamUpload=async function(){const c=currentCaseCopy();if(!c)return toast('Open or save a case first');
 const n=prompt('Team case name',c.name||'Team case');if(n===null)return;
 try{const r=await api('/cases',{method:'POST',body:JSON.stringify({name:n,data:{...c,name:n}})});
  CT_TEAM.open={id:r.id,version:r.version,my_role:'owner',name:n};toast('Uploaded to team cases');refresh()}catch(e){toast('Upload failed: '+e.message)}};
window.ctTeamOpen=async function(id){try{const c=await api('/cases/'+encodeURIComponent(id));const data=c.data||{};
  const local={...data,id:data.id||('team-'+c.id)};await Store.put(local);await openCase(local.id);
  CT_TEAM.open={id:c.id,version:c.version,my_role:c.my_role,name:c.name};toast(`Opened team case “${c.name}” (version ${c.version}, your role: ${c.my_role})`);ctTeam(false)}catch(e){toast('Open failed: '+e.message)}};
window.ctTeamSave=async function(){const o=CT_TEAM.open;if(!o)return;const c=currentCaseCopy();if(!c)return toast('Nothing to save');
 try{const r=await api('/cases/'+encodeURIComponent(o.id),{method:'PUT',body:JSON.stringify({name:o.name,data:c,version:o.version})});
  o.version=r.version;toast(`Saved team case (version ${r.version})`);if(document.getElementById('tmm').classList.contains('on'))refresh()}
 catch(e){if(e.status===409){const d=e.detail||{};alert(`Someone else saved this team case (now version ${d.version}, by ${d.updated_by||'?'}). Open it again from Team cases to get their changes; your changes are still in this browser's copy.`)}else toast('Save failed: '+e.message)}};
window.ctTeamDetach=function(){CT_TEAM.open=null;refresh()};
window.ctTeamDelete=async function(id){if(!confirm('Delete this team case for everyone? Export it first if unsure.'))return;
 try{await api('/cases/'+encodeURIComponent(id),{method:'DELETE'});if(CT_TEAM.open&&CT_TEAM.open.id===id)CT_TEAM.open=null;refresh()}catch(e){toast(e.message)}};
window.ctTeamMembers=async function(id){const box=document.getElementById('tm_members');
 try{const j=await api('/cases/'+encodeURIComponent(id)+'/members');
  box.innerHTML=`<h4>Members</h4><div class="tw"><table><tr><th>User</th><th>Case role</th><th>Added by</th><th></th></tr>${j.members.map(m=>`<tr><td>${E(m.username)}</td><td><select onchange="ctTeamSetMember('${E(id)}',this.dataset.u,this.value)" data-u="${E(m.username)}">${['owner','editor','viewer'].map(r=>`<option ${r===m.role?'selected':''}>${r}</option>`).join('')}</select></td>
  <td>${E(m.added_by||'')}</td><td><button class="btn sm" onclick="ctTeamRemoveMember('${E(id)}',this.dataset.u)" data-u="${E(m.username)}">Remove</button></td></tr>`).join('')}</table></div>
  <div class="row2"><input id="tm_mu" placeholder="username"><select id="tm_mr"><option>viewer</option><option>editor</option><option>owner</option></select><button class="btn sm" onclick="ctTeamSetMember('${E(id)}',document.getElementById('tm_mu').value.trim(),document.getElementById('tm_mr').value)">Add / change</button></div>`}catch(e){box.innerHTML=`<div class="ban">${E(e.message)}</div>`}};
window.ctTeamSetMember=async function(id,u,role){if(!u)return;try{await api(`/cases/${encodeURIComponent(id)}/members/${encodeURIComponent(u)}`,{method:'PUT',body:JSON.stringify({role})});await casesTab();ctTeamMembers(id)}catch(e){toast(e.message)}};
window.ctTeamRemoveMember=async function(id,u){try{await api(`/cases/${encodeURIComponent(id)}/members/${encodeURIComponent(u)}`,{method:'DELETE'});await casesTab();ctTeamMembers(id)}catch(e){toast(e.message)}};
async function usersTab(){const body=document.getElementById('tm_body');
 try{const j=await api('/users');
  body.innerHTML=`<h4>Users</h4><div class="tw"><table><tr><th>Username</th><th>Role</th><th>Status</th><th>Created</th><th>By</th><th></th></tr>
  <tr><td>${E(j.bootstrap_admin)}</td><td>admin</td><td>bootstrap admin (environment variables)</td><td>–</td><td>–</td><td></td></tr>
  ${j.users.map(u=>`<tr><td>${E(u.username)}</td><td><select onchange="ctTeamUserPatch(this.dataset.u,{role:this.value})" data-u="${E(u.username)}">${['admin','investigator','viewer'].map(r=>`<option ${r===u.role?'selected':''}>${r}</option>`).join('')}</select></td>
   <td>${u.disabled?'disabled':'active'}</td><td>${dt(u.created)}</td><td>${E(u.created_by||'')}</td><td><button class="btn sm" onclick="ctTeamUserPatch(this.dataset.u,{disabled:${u.disabled?'false':'true'}})" data-u="${E(u.username)}">${u.disabled?'Enable':'Disable'}</button>
   <button class="btn sm" onclick="ctTeamUserPw(this.dataset.u)" data-u="${E(u.username)}">Set password</button></td></tr>`).join('')}</table></div>
  <h4>Create a team login (no public sign-up)</h4><div class="row2"><input id="tm_nu" placeholder="username" autocomplete="off"><input id="tm_np" type="password" placeholder="password (12+ characters)" autocomplete="new-password">
  <select id="tm_nr"><option>investigator</option><option>viewer</option><option>admin</option></select><button class="btn sm pri" onclick="ctTeamUserCreate()">Create user</button></div>
  <div class="dim" style="font-size:11px">Tell the user their password through a separate secure channel. They sign in at the browser's sign-in prompt with this username and password.</div>`}catch(e){body.innerHTML=`<div class="ban">${E(e.message)}</div>`}}
window.ctTeamUserCreate=async function(){const u=document.getElementById('tm_nu').value.trim(),p=document.getElementById('tm_np').value,r=document.getElementById('tm_nr').value;
 try{await api('/users',{method:'POST',body:JSON.stringify({username:u,password:p,role:r})});toast('User created');usersTab()}catch(e){toast(e.message)}};
window.ctTeamUserPatch=async function(u,patch){try{await api('/users/'+encodeURIComponent(u),{method:'PATCH',body:JSON.stringify(patch)});usersTab()}catch(e){toast(e.message);usersTab()}};
window.ctTeamUserPw=async function(u){const p=prompt(`New password for ${u} (12+ characters)`);if(!p)return;ctTeamUserPatch(u,{password:p})};
async function auditTab(){const body=document.getElementById('tm_body');
 try{const j=await api('/audit');const v=j.verify||{};
  body.innerHTML=`<h4>Team audit log (${j.entries.length} shown) · hash chain ${v.ok?'verified ✓':'FAILED at #'+E(v.at)}</h4><div class="tw"><table><tr><th>#</th><th>Time</th><th>User</th><th>Action</th><th>Case</th><th>Target</th><th>Detail</th></tr>
  ${j.entries.map(e=>`<tr><td>${e.seq}</td><td>${dt(e.t)}</td><td>${E(e.actor)}</td><td>${E(e.action)}</td><td>${E(e.case_id||'')}</td><td>${E(e.target||'')}</td><td>${E(e.detail||'')}</td></tr>`).join('')}</table></div>`}catch(e){body.innerHTML=`<div class="ban">${E(e.message)}</div>`}}
// storage banner in the cases drawer on load
setTimeout(async()=>{try{drawerBanner(await api('/me'))}catch(e){}},2500);
})();
