/* NetProbe 前端逻辑（无框架，离线可用） */
const $ = (s, r=document) => r.querySelector(s);
const $$ = (s, r=document) => [...r.querySelectorAll(s)];
const api = (url, opt={}) => fetch(url, Object.assign({headers:{'Content-Type':'application/json'}, cache:'no-store'}, opt));
const jget = async u => (await api(u)).json();
const jpost = async (u, b) => (await api(u, {method:'POST', body: JSON.stringify(b||{})})).json();
let TOKEN_OK = true;

function toast(msg){
  const t=$('#toast'); t.textContent=msg; t.classList.remove('hidden');
  clearTimeout(t._t); t._t=setTimeout(()=>t.classList.add('hidden'),2200);
}
function esc(s){return (s==null?'':String(s)).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}

/* ---------- 登录 ---------- */
async function boot(){
  const me = await jget('/api/me').catch(()=>({authenticated:false}));
  if(me.authenticated){ enterApp(); } else { $('#login').classList.remove('hidden'); }
  $('#lg-btn').onclick = doLogin;
  $('#lg-pw').addEventListener('keydown', e=>{ if(e.key==='Enter') doLogin(); });
}
async function doLogin(){
  const u=$('#lg-user').value.trim(), p=$('#lg-pw').value;
  const r = await jpost('/api/login',{username:u,password:p}).catch(()=>({ok:false,msg:'网络错误'}));
  if(r.ok){ $('#login').classList.add('hidden'); enterApp(); }
  else { $('#lg-msg').textContent=r.msg||'登录失败'; $('#lg-msg').className='msg err'; }
}
function enterApp(){
  $('#login').classList.add('hidden');
  $('#app').classList.remove('hidden');
  jget('/api/me').then(m=>{ if(m.user) $('#cur-user').textContent=m.user;
    if(m.version) $('#ver').textContent='v'+m.version; });
  initNav(); initAssets(); initRules(); initLocations(); initSchedules(); initReports(); initLogs(); initUsers();
  setupDashTitleEdit();
  setupSidebarToggle();
  loadDashboard(); startPolling();
}

/* 侧边栏收起/展开（小三角箭头，便于全屏展示） */
function setupSidebarToggle(){
  const btn=$('#sidebar-toggle'); const app=$('#app'); if(!btn||!app) return;
  btn.addEventListener('click', ()=>{
    const collapsed=app.classList.toggle('collapsed');
    btn.textContent=collapsed?'▶':'◀';
    btn.title=collapsed?'展开侧边栏':'收起侧边栏';
  });
}

/* 大屏实时时钟（中文格式，右对齐） */
let _clockTimer=null;
function startDashClock(){
  if(_clockTimer) return;
  const el=$('#dash-clock'); if(!el) return;
  const tick=()=>{ const d=new Date(); const wd=['日','一','二','三','四','五','六'][d.getDay()];
    const p=n=>String(n).padStart(2,'0');
    el.textContent=`${d.getFullYear()}年${p(d.getMonth()+1)}月${p(d.getDate())}日 星期${wd} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  };
  tick(); _clockTimer=setInterval(tick,1000);
}

/* 大屏标题可编辑（hover 出铅笔，点击编辑并持久化） */
function setupDashTitleEdit(){
  if(window._dashTitleInit) return; window._dashTitleInit=true;
  const wrap=$('#dash-title-wrap'); if(!wrap) return;
  wrap.addEventListener('click', async ()=>{
    if(window._dashTitleEditing) return;
    window._dashTitleEditing=true;
    const cur=$('#dash-title').textContent;
    const input=document.createElement('input'); input.id='dash-title-input'; input.className='dash-title-input'; input.value=cur;
    $('#dash-title').replaceWith(input); input.focus(); input.select();
    let done=false;
    const finish=async (save)=>{ if(done) return; done=true;
      const val=input.value.trim()||'大屏首页';
      if(save){ await api('/api/setting/dash_title',{method:'PUT',body:JSON.stringify({value:val})}).then(x=>x.json()).catch(()=>{}); }
      const ns=document.createElement('span'); ns.id='dash-title'; ns.className='dash-title'; ns.textContent=val;
      input.replaceWith(ns); window._dashTitleEditing=false;
    };
    input.addEventListener('keydown', e=>{ if(e.key==='Enter') finish(true); else if(e.key==='Escape') finish(false); });
    input.addEventListener('blur', ()=>finish(true));
  });
}

/* ---------- 轮询 ---------- */
let pollTimer=null;
function startPolling(){
  if(pollTimer) clearInterval(pollTimer);
  pollTimer=setInterval(()=>{ if(!$('#sec-dashboard').classList.contains('hidden')) loadDashboard();
    loadGlobalProgress(); }, 1500);
  loadGlobalProgress();
}
async function loadGlobalProgress(){
  const tasks = await jget('/api/tasks/active').catch(()=>[]);
  const box=$('#global-progress');
  if(!tasks.length){ box.classList.add('hidden'); return; }
  box.classList.remove('hidden');
  box.innerHTML = tasks.map(t=>{
    const d=t.detail_obj||{}; const pct=t.progress||0;
    const kind = t.kind==='network_scan'?'资产测绘':'资产探活';
    return `<div class="gp-item"><div class="gp-row"><span>${kind} #${t.id.slice(0,6)} · ${esc(d.msg||'')}</span><span>${pct}%</span></div>
      <div class="gp-bar"><i style="width:${pct}%"></i></div></div>`;
  }).join('');
}

/* ---------- 大屏 ---------- */
function fmtBytes(n){ if(n==null) return '—'; n=+n; const u=['B','KB','MB','GB','TB']; let i=0; while(n>=1024&&i<u.length-1){n/=1024;i++;} if(i===0) return Math.round(n)+u[i]; let s=n.toFixed(2); s=s.replace(/\.?0+$/,''); return s+u[i]; }
function fmtPct(n){ return n==null?'—':n+'%'; }
async function loadDashboard(){
  const d = await jget('/api/dashboard').catch(()=>null);
  if(!d) return;
  $('#d-total').textContent=d.total; $('#d-online').textContent=d.online;
  $('#d-offline').textContent=d.offline; $('#d-unknown').textContent=d.unknown;
  $('#d-week').textContent=d.new_week;
  if($('#ver') && d.version) $('#ver').textContent='v'+d.version;
  if(!window._dashTitleLoaded){ jget('/api/setting/dash_title').then(r=>{ if(r&&r.value) $('#dash-title').textContent=r.value; }).catch(()=>{}).finally(()=>{ window._dashTitleLoaded=true; }); }
  startDashClock();
  const tk=$('#dash-tasks');
  tk.innerHTML = d.running.length ? d.running.map(t=>{
    const o=t.detail_obj||{}; const p=t.progress||0;
    return `<div class="task-line"><div class="t-row"><span>${t.kind==='network_scan'?'资产测绘':'资产探活'} #${t.id.slice(0,6)} · ${esc(o.msg||'进行中')}</span><span>${p}%</span></div>
      <div class="t-bar"><i style="width:${p}%"></i></div></div>`;
  }).join('') : '<div class="empty">暂无进行中的任务</div>';
  const of=$('#dash-offline');
  of.innerHTML = d.offline_list.length ? d.offline_list.map(a=>`<div class="off-item"><span>${esc(a.ip)} ${esc(a.name||'')}</span><span class="tag off">离线 ${esc(a.last_seen||'')}</span></div>`).join('') : '<div class="empty">暂无离线资产</div>';
  const op=$('#dash-ops');
  op.innerHTML = d.recent_ops.length ? d.recent_ops.map(o=>`<div class="off-item"><span>${esc(o.ts)} ${esc(o.username)}</span><span>${esc(o.action)} ${esc(o.target||'')}</span></div>`).join('') : '<div class="empty">暂无</div>';
  // 本机状态 / 流量
  const h=d.host||{};
  if($('#h-cpu')){
    $('#h-cpu').textContent=fmtPct(h.cpu);
    $('#h-mem').textContent=fmtPct(h.mem);
    $('#h-boot').textContent=h.boot_time||'—';
    $('#h-uptime').textContent=h.uptime||'—';
    $('#h-up').textContent=fmtBytes(h.net_up)+'/s';
    $('#h-down').textContent=fmtBytes(h.net_down)+'/s';
    $('#h-sent').textContent=fmtBytes(h.net_sent_total);
    $('#h-recv').textContent=fmtBytes(h.net_recv_total);
  }
  // 本周纪要
  if($('#memo-view')){
    $('#memo-view').textContent = d.memo ? d.memo : '（暂无纪要，点击右上角“编辑”添加）';
    if(!window._memoInit){
      window._memoInit=true;
      $('#memo-edit').onclick=()=>{ $('#memo-view').classList.add('hidden'); $('#memo-ta').classList.remove('hidden'); $('#memo-actions').classList.remove('hidden');
        const cur=$('#memo-view').textContent; $('#memo-ta').value = cur && cur.indexOf('（暂无纪要')===0 ? '' : cur; };
      $('#memo-cancel').onclick=()=>{ $('#memo-view').classList.remove('hidden'); $('#memo-ta').classList.add('hidden'); $('#memo-actions').classList.add('hidden'); };
      $('#memo-save').onclick=async()=>{ const r=await api('/api/memo',{method:'PUT',body:JSON.stringify({key:'weekly',content:$('#memo-ta').value})}).then(x=>x.json());
        if(r.ok){ toast('已保存'); const v=$('#memo-ta').value; $('#memo-view').textContent=v||'（暂无纪要，点击右上角“编辑”添加）';
          $('#memo-view').classList.remove('hidden'); $('#memo-ta').classList.add('hidden'); $('#memo-actions').classList.add('hidden'); }
        else toast('失败'); };
    }
  }
}

/* ---------- 导航 ---------- */
function initNav(){
  $$('.sidebar nav a').forEach(a=>a.onclick=()=>{
    $$('.sidebar nav a').forEach(x=>x.classList.remove('active'));
    a.classList.add('active');
    const sec=a.dataset.sec;
    $$('.section').forEach(s=>s.classList.add('hidden'));
    $('#sec-'+sec).classList.remove('hidden');
    if(sec==='dashboard') loadDashboard();
    if(sec==='assets') loadAssets();
    if(sec==='rules'){ loadDevRules(); loadSegRules(); }
    if(sec==='locations') loadLocations();
    if(sec==='schedules') loadSchedules('network_scan','sch-table');
    if(sec==='probesched') loadSchedules('asset_probe','psch-table');
    if(sec==='users') loadUsers();
    if(sec==='logs') loadLogs();
  });
  $('#btn-logout').onclick=async()=>{ await api('/api/logout',{method:'POST'}); location.reload(); };
}

/* ---------- 资产 ---------- */
let ASSETS=[], ASSET_PAGE=1, ASSET_PAGE_SIZE=100, ASSET_TOTAL=0, ASSET_FILTERS={};
const ASSET_FILTER_COLS=[
  {f:'f_ip',    label:'IP',        type:'text',   ph:'IP模糊'},
  {f:'f_name',  label:'名称/编号', type:'text',   ph:'名称/编号'},
  {f:'f_dtype', label:'设备类型',  type:'text',    ph:'设备类型'},
  {f:'f_conf',  label:'分类依据',  type:'select', opts:['manual:手动','rule:规则','auto:自动','unknown:未知']},
  {f:'f_status',label:'状态',      type:'select', opts:['online:在线','offline:离线','unknown:未知']},
  {f:'f_seg',   label:'网段/区域', type:'text',   ph:'网段'},
  {f:'f_loc',   label:'安装位置',  type:'text',   ph:'位置'},
  {f:'f_udept', label:'使用部门',  type:'text',   ph:'部门'},
  {f:'f_person',label:'责任人',    type:'text',   ph:'责任人'},
];
function initAssets(){
  $('#a-search').onclick=()=>{ ASSET_PAGE=1; loadAssets(); };
  $('#a-q').addEventListener('keydown',e=>{if(e.key==='Enter'){ ASSET_PAGE=1; loadAssets(); }});
  $('#a-type').onchange=()=>{ ASSET_PAGE=1; loadAssets(); };
  $('#a-status').onchange=()=>{ ASSET_PAGE=1; loadAssets(); };
  $('#a-seg').onchange=()=>{ ASSET_PAGE=1; loadAssets(); };
  $('#a-pagesize').onchange=()=>{ ASSET_PAGE_SIZE=+$('#a-pagesize').value||100; ASSET_PAGE=1; loadAssets(); };
  $('#a-prev').onclick=()=>{ if(ASSET_PAGE>1){ ASSET_PAGE--; loadAssets(); } };
  $('#a-next').onclick=()=>{ const pages=Math.max(1,Math.ceil(ASSET_TOTAL/ASSET_PAGE_SIZE)); if(ASSET_PAGE<pages){ ASSET_PAGE++; loadAssets(); } };
  $('#a-all').onchange=e=>{ $$('#assets-table tbody input[type=checkbox]').forEach(c=>c.checked=e.target.checked); };
  $('#a-add').onclick=()=>openAssetModal(null);
  $('#a-probe').onclick=probeSelected;
  $('#a-batch-edit').onclick=batchEdit;
  $('#a-batch-del').onclick=batchDelete;
  $('#a-scan').onclick=openScanModal;
  // 设备类型下拉
  const types=['服务器','交换机','工作站','硬盘录像机','监控摄像机','门禁控制器','网络设备(Web)','未分类'];
  $('#a-type').innerHTML='<option value="">全部类型</option>'+types.map(t=>`<option>${t}</option>`).join('');
  // 每列筛选：点击表头小三角弹出筛选框
  const pop=$('#filter-pop');
  const closePop=()=>{ pop.classList.add('hidden'); pop.innerHTML=''; };
  window._closeColFilter=closePop;
  $$('#assets-table th[data-filter]').forEach(th=>{
    th.onclick=()=>openColFilter(th, th.dataset.filter);
  });
  document.addEventListener('click', e=>{
    if(pop.classList.contains('hidden')) return;
    if(pop.contains(e.target)) return;
    if(e.target.closest('#assets-table th[data-filter]')) return;
    closePop();
  });
}
function openColFilter(th, f){
  const col=ASSET_FILTER_COLS.find(c=>c.f===f); if(!col) return;
  const pop=$('#filter-pop');
  let ctrl;
  if(col.type==='select'){
    const opts=['<option value="">全部</option>'].concat(col.opts.map(o=>{
      const [v,l]=String(o).split(':');
      return `<option value="${esc(v)}" ${ASSET_FILTERS[f]===v?'selected':''}>${esc(l)}</option>`;
    }));
    ctrl=`<select class="fp-ctrl" id="fp-ctrl">${opts.join('')}</select>`;
  } else {
    ctrl=`<input class="fp-ctrl" id="fp-ctrl" placeholder="${esc(col.ph)}" value="${esc(ASSET_FILTERS[f]||'')}">`;
  }
  pop.innerHTML=`<div class="fp-head"><span>${esc(col.label)} 筛选</span><button class="fp-clear row-btn" data-f="${f}">清除</button></div>${ctrl}`;
  const r=th.getBoundingClientRect();
  const maxLeft=window.innerWidth-200;
  pop.style.left=Math.min(Math.max(8,r.left),Math.max(8,maxLeft))+'px';
  pop.style.top=(r.bottom+6)+'px';
  pop.classList.remove('hidden');
  const c=$('#fp-ctrl');
  const apply=()=>{ ASSET_FILTERS[f]=c.value.trim(); if(ASSET_FILTERS[f]==='') delete ASSET_FILTERS[f];
    $$('#assets-table th[data-filter]').forEach(x=>x.classList.toggle('filtered', !!ASSET_FILTERS[x.dataset.filter]));
    ASSET_PAGE=1; loadAssets(); };
  c.addEventListener('input', apply);
  c.addEventListener('change', apply);
  if(c.tagName==='INPUT') c.focus();
  pop.querySelector('.fp-clear').addEventListener('click', e=>{ e.stopPropagation();
    delete ASSET_FILTERS[f]; th.classList.remove('filtered'); ASSET_PAGE=1; loadAssets(); closeColFilter(); });
}
function closeColFilter(){ const pop=$('#filter-pop'); pop.classList.add('hidden'); pop.innerHTML=''; }
async function refreshFilters(){
  const segs=[...new Set(ASSETS.map(a=>a.segment_label).filter(Boolean))];
  const cur=$('#a-seg').value;
  $('#a-seg').innerHTML='<option value="">全部网段</option>'+segs.map(s=>`<option ${s===cur?'selected':''}>${esc(s)}</option>`).join('');
}
async function loadAssets(){
  const q=$('#a-q').value, t=$('#a-type').value, s=$('#a-status').value, seg=$('#a-seg').value;
  let url='/api/assets?page='+ASSET_PAGE+'&page_size='+ASSET_PAGE_SIZE+'&';
  if(q) url+='q='+encodeURIComponent(q)+'&';
  if(t) url+='type='+encodeURIComponent(t)+'&';
  if(s) url+='status='+s+'&';
  if(seg) url+='segment='+encodeURIComponent(seg)+'&';
  Object.entries(ASSET_FILTERS).forEach(([k,v])=>{ if(v) url+=k+'='+encodeURIComponent(v)+'&'; });
  const data = await jget(url).catch(()=>({items:[],total:0,page:ASSET_PAGE,page_size:ASSET_PAGE_SIZE}));
  ASSETS = data.items||[];
  ASSET_TOTAL = data.total||0;
  refreshFilters();
  const tb=$('#assets-table tbody');
  if(!ASSETS.length){ tb.innerHTML='<tr><td colspan="13" class="empty">暂无资产，请先执行网段测绘或手动录入</td></tr>'; renderPager(data); return; }
  tb.innerHTML=ASSETS.map(a=>{
    const st=a.status==='online'?'<span class="tag on">在线</span>':a.status==='offline'?'<span class="tag off">离线</span>':'<span class="tag un">未知</span>';
    const conf=a.confidence==='manual'?'<span class="tag manual">手动</span>':a.confidence==='rule'?'<span class="tag">规则</span>':'<span class="tag un">自动</span>';
    const plan = a.plan ? '<span class="tag plan">'+esc(a.plan)+'</span>' : probeText(a);
    return `<tr>
      <td><input type="checkbox" class="arow" data-id="${a.id}"></td>
      <td>${esc(a.ip)}</td>
      <td>${esc(a.name||'')}<br><span class="muted">${esc(a.asset_no||'')}</span></td>
      <td>${esc(a.device_type)}</td><td>${conf}</td>
      <td>${st}</td><td>${esc(a.segment_label||'')}</td><td>${esc(a.location_text||'')}</td>
      <td>${esc(a.use_dept||'')}</td><td>${esc(a.use_person||a.device_person||'')}</td>
      <td>${esc(a.last_seen||'')}</td>
      <td>${plan}</td>
      <td><button class="row-btn primary" onclick="openAssetModal(${a.id})">编辑</button>
          <button class="row-btn" onclick="probeOne(${a.id})">探活</button>
          <button class="row-btn danger" onclick="delAsset(${a.id})">删</button></td>
    </tr>`;
  }).join('');
  renderPager(data);
}
function probeText(a){
  const m=a.probe_mode;
  if(m==='minutes') return '<span class="tag">每 '+(a.probe_minutes||5)+' 分钟</span>';
  if(m==='hours') return '<span class="tag">每 '+(a.probe_hours||1)+' 小时</span>';
  if(m==='daily') return '<span class="tag">每天 '+(a.probe_time||'09:00')+'</span>';
  return '<span class="tag un">不探活</span>';
}
function renderPager(data){
  const total=data.total||0, page=data.page||1, ps=data.page_size||ASSET_PAGE_SIZE;
  const pages=Math.max(1,Math.ceil(total/ps));
  $('#a-pagenum').textContent=page+' / '+pages;
  $('#a-total').textContent='共 '+total+' 条';
  $('#a-prev').disabled = page<=1;
  $('#a-next').disabled = page>=pages;
}
function selectedIds(){ return $$('#assets-table .arow:checked').map(c=>+c.dataset.id); }
async function probeSelected(){
  const ids=selectedIds(); if(!ids.length){ toast('请先勾选资产'); return; }
  const r=await jpost('/api/probe/start',{ids}); if(r.ok){ toast('已启动探活任务'); } else toast(r.error||'失败');
}
window.probeOne=async function(id){ const r=await jpost('/api/probe/start',{ids:[id]}); toast(r.ok?'已探活':'失败'); };
window.delAsset=async function(id){
  if(!confirm('确认删除该资产？')) return;
  const r=await api('/api/assets/'+id,{method:'DELETE'}).then(x=>x.json());
  toast(r.ok?'已删除':'失败'); if(r.ok) loadAssets();
};
async function batchDelete(){
  const ids=selectedIds(); if(!ids.length){ toast('请先勾选资产'); return; }
  if(!confirm('确认批量删除选中的 '+ids.length+' 个资产？')) return;
  const r=await jpost('/api/assets/batch-delete',{ids}).catch(()=>({ok:false}));
  toast(r.ok?('已删除 '+ids.length+' 个'):(r.error||'删除失败')); if(r.ok) loadAssets();
}
async function batchEdit(){
  const ids=selectedIds(); if(!ids.length){ toast('请先勾选资产'); return; }
  const opts=await getLocOptions();
  const locOpts='<option value="">（不修改/未设置）</option>'+opts.map(o=>`<option value="${o.id}">${esc(o.name)}</option>`).join('');
  const types=['服务器','交换机','工作站','硬盘录像机','监控摄像机','门禁控制器','网络设备(Web)','未分类'];
  const typeOpts=types.map(t=>`<option value="${t}">${t}</option>`).join('');
  const body=`
    <div class="hint">将对选中的 <b>${ids.length}</b> 个资产统一设置以下字段（仅勾选的字段会被修改，留空=不修改）。</div>
    <div class="full"><label><input type="checkbox" id="be-type-c"> 设备类型</label>
      <select id="be-type" disabled>${typeOpts}</select></div>
    <div class="full"><label><input type="checkbox" id="be-loc-c"> 安装位置</label>
      <select id="be-loc" disabled>${locOpts}</select></div>
    <div class="full"><label><input type="checkbox" id="be-udept-c"> 使用部门</label><input id="be-udept" disabled></div>
    <div class="full"><label><input type="checkbox" id="be-rdept-c"> 负责部门</label><input id="be-rdept" disabled></div>
    <div class="full"><label><input type="checkbox" id="be-up-c"> 使用责任人</label><input id="be-up" disabled></div>
    <div class="full"><label><input type="checkbox" id="be-dp-c"> 设备责任人</label><input id="be-dp" disabled></div>
    <div class="full"><label><input type="checkbox" id="be-status-c"> 状态</label>
      <select id="be-status" disabled><option value="online">在线</option><option value="offline">离线</option><option value="unknown">未知</option></select></div>
    <div class="full"><label><input type="checkbox" id="be-notes-c"> 备注</label><input id="be-notes" disabled></div>`;
  showModal('批量编辑资产', body, async ()=>{
    const fields={};
    if($('#be-type-c').checked) fields.device_type=$('#be-type').value;
    if($('#be-loc-c').checked) fields.location_id=$('#be-loc').value?+$('#be-loc').value:'';
    if($('#be-udept-c').checked) fields.use_dept=$('#be-udept').value;
    if($('#be-rdept-c').checked) fields.resp_dept=$('#be-rdept').value;
    if($('#be-up-c').checked) fields.use_person=$('#be-up').value;
    if($('#be-dp-c').checked) fields.device_person=$('#be-dp').value;
    if($('#be-status-c').checked) fields.status=$('#be-status').value;
    if($('#be-notes-c').checked) fields.notes=$('#be-notes').value;
    if(!Object.keys(fields).length){ toast('请至少勾选一个字段'); return; }
    const r=await jpost('/api/assets/batch-update',{ids,fields}).catch(()=>({ok:false}));
    toast(r.ok?('已更新 '+ids.length+' 个'):(r.error||'更新失败')); if(r.ok){ hideModal(); loadAssets(); }
  });
  // 勾选启用对应输入
  const bind=(c,i)=>{ $('#'+c).onchange=e=>{ $('#'+i).disabled=!e.target.checked; }; };
  bind('be-type-c','be-type'); bind('be-loc-c','be-loc'); bind('be-udept-c','be-udept');
  bind('be-rdept-c','be-rdept'); bind('be-up-c','be-up'); bind('be-dp-c','be-dp');
  bind('be-status-c','be-status'); bind('be-notes-c','be-notes');
}

/* 资产编辑/新增弹窗 */
let LOC_TREE=null;
async function getLocOptions(){
  const d=await jget('/api/locations').catch(()=>({tree:[]}));
  LOC_TREE=d.tree;
  const out=[]; const walk=(nodes,depth)=>nodes.forEach(n=>{ out.push({id:n.id,name:'　'.repeat(depth)+n.name,depth});
    walk(n.children,depth+1); });
  walk(d.tree,0); return out;
}
async function openAssetModal(id){
  const opts=await getLocOptions();
  let a={ip:'',name:'',asset_no:'',device_type:'未分类',install_date:'',use_dept:'',resp_dept:'',
    use_person:'',device_person:'',notes:'',location_id:'',probe_mode:'off',probe_minutes:'',probe_hours:'',probe_time:''};
  let title='手动录入资产';
  if(id){ const r=await jget('/api/assets/'+id); if(r&&r.ip){ a=Object.assign(a,r); title='编辑资产 #'+id; } }
  const locOpts='<option value="">（未设置）</option>'+opts.map(o=>`<option value="${o.id}" ${a.location_id==o.id?'selected':''}>${esc(o.name)}</option>`).join('');
  const body=`
    <div class="full"><label>IP 地址 *</label><input id="m-ip" value="${esc(a.ip)}" ${id?'disabled':''}></div>
    <div><label>资产名称</label><input id="m-name" value="${esc(a.name)}"></div>
    <div><label>资产编号</label><input id="m-no" value="${esc(a.asset_no)}"></div>
    <div><label>设备类型</label><input id="m-type" value="${esc(a.device_type)}" list="dtlist"><datalist id="dtlist">
      <option>服务器</option><option>交换机</option><option>工作站</option><option>硬盘录像机</option>
      <option>监控摄像机</option><option>门禁控制器</option><option>网络设备(Web)</option><option>未分类</option></datalist></div>
    <div><label>安装日期</label><input id="m-date" type="date" value="${esc(a.install_date)}"></div>
    <div><label>安装位置（多层级）</label><select id="m-loc">${locOpts}</select></div>
    <div><label>使用部门</label><input id="m-udept" value="${esc(a.use_dept)}"></div>
    <div><label>负责部门</label><input id="m-rdept" value="${esc(a.resp_dept)}"></div>
    <div><label>使用责任人</label><input id="m-up" value="${esc(a.use_person)}"></div>
    <div><label>设备责任人</label><input id="m-dp" value="${esc(a.device_person)}"></div>
    <div><label>探活周期</label><select id="m-pm">
      <option value="off" ${a.probe_mode==='off'?'selected':''}>不探活</option>
      <option value="minutes" ${a.probe_mode==='minutes'?'selected':''}>每 N 分钟</option>
      <option value="hours" ${a.probe_mode==='hours'?'selected':''}>每 N 小时</option>
      <option value="daily" ${a.probe_mode==='daily'?'selected':''}>每天某时刻</option></select></div>
    <div id="m-pm-box"></div>
    <div class="full"><label>备注</label><input id="m-notes" value="${esc(a.notes)}"></div>`;
  showModal(title, body, async ()=>{
    const pm=$('#m-pm').value;
    const data={name:$('#m-name').value,asset_no:$('#m-no').value,device_type:$('#m-type').value,
      install_date:$('#m-date').value,use_dept:$('#m-udept').value,resp_dept:$('#m-rdept').value,
      use_person:$('#m-up').value,device_person:$('#m-dp').value,notes:$('#m-notes').value,
      location_id:$('#m-loc').value?+$('#m-loc').value:'',probe_mode:pm};
    if(pm==='minutes') data.probe_minutes=+$('#m-pmval').value||5;
    if(pm==='hours') data.probe_hours=+$('#m-pmval').value||1;
    if(pm==='daily') data.probe_time=$('#m-ptime').value||'09:00';
    let r;
    if(id){ r=await api('/api/assets/'+id,{method:'PUT',body:JSON.stringify(data)}).then(x=>x.json()); }
    else { data.ip=$('#m-ip').value.trim(); r=await jpost('/api/assets',data); }
    if(r.ok){ toast('已保存'); hideModal(); loadAssets(); } else toast(r.error||'保存失败');
  });
  // 探活周期子控件
  const pmBox=$('#m-pm-box');
  const renderPm=()=>{ const v=$('#m-pm').value;
    pmBox.innerHTML = v==='minutes'||v==='hours'
      ? `<label>间隔数值</label><input id="m-pmval" type="number" value="${a.probe_minutes||a.probe_hours||''}" placeholder="${v==='minutes'?'分钟':'小时'}">`
      : v==='daily' ? `<label>每日时刻</label><input id="m-ptime" type="time" value="${a.probe_time||'09:00'}">` : ''; };
  $('#m-pm').onchange=renderPm; renderPm();
}
async function openScanModal(){
  const opts=await getLocOptions();
  const locOpts='<option value="">（未设置）</option>'+opts.map(o=>`<option value="${o.id}">${esc(o.name)}</option>`).join('');
  showModal('网段测绘', `<div class="full"><label>目标网段（支持以下任意写法，可逗号/空格/换行混用）</label>
    <div class="hint">示例：<br>192.168.1.0/24 &nbsp; 或 &nbsp; 10.0.0.1-10.0.0.50 &nbsp; 或 &nbsp; 192.168.1.0/24,10.0.0.1-10.0.0.50</div>
    <textarea id="m-sub" rows="4" placeholder="192.168.1.0/24&#10;10.0.0.1-10.0.0.50&#10;172.16.21.0/24"></textarea></div>
    <div><label>安装位置（多层级）</label><select id="m-loc">${locOpts}</select></div>
    <div class="full" style="display:flex;align-items:center;gap:8px;margin-top:10px">
      <input type="checkbox" id="m-pf" checked style="width:auto">
      <label for="m-pf" style="margin:0">ping 不通时继续端口探测（推荐内网/禁用 ICMP 的网络）</label>
    </div>`, async ()=>{
    const r=await jpost('/api/scan/start',{subnets:$('#m-sub').value, port_fallback:$('#m-pf').checked,
      location_id:$('#m-loc').value?+$('#m-loc').value:''});
    if(r.ok){ toast('已启动测绘任务（后台静默运行），可在大屏查看进度'); hideModal(); } else toast(r.error||'启动失败');
  });
}

/* ---------- 分类规则 ---------- */
function initRules(){
  $$('.tab').forEach(t=>t.onclick=()=>{ $$('.tab').forEach(x=>x.classList.remove('active'));
    t.classList.add('active'); $('#tab-dev').classList.toggle('hidden',t.dataset.tab!=='dev');
    $('#tab-seg').classList.toggle('hidden',t.dataset.tab!=='seg'); });
  $('#dev-add').onclick=()=>editDevRule(null);
  $('#seg-add').onclick=()=>editSegRule(null);
}
async function loadDevRules(){
  const rows=await jget('/api/rules/device').catch(()=>[]);
  $('#dev-table tbody').innerHTML=rows.length?rows.map(r=>`<tr>
    <td>${esc(r.name)}</td><td>${r.enabled?'<span class="tag on">启用</span>':'<span class="tag un">停用</span>'}</td>
    <td>${r.priority}</td><td>${esc(r.match_type)}</td><td>${esc(r.match_value)}</td>
    <td>${esc(r.device_type)}</td><td>${esc(r.note)}</td>
    <td><button class="row-btn primary" onclick="editDevRule(${r.id})">编辑</button>
        <button class="row-btn danger" onclick="delDevRule(${r.id})">删</button></td></tr>`).join('')
    :'<tr><td colspan="8" class="empty">暂无规则</td></tr>';
}
window.editDevRule=function(id){
  showModal('设备类型规则', `<div class="full"><label>规则名称</label><input id="d-name"></div>
    <div><label>匹配类型</label><select id="d-mt"><option value="port">port(端口)</option><option value="keyword">keyword(关键字)</option><option value="mac_oui">mac_oui(MAC前缀)</option></select></div>
    <div><label>匹配值</label><input id="d-mv" placeholder="如 554 / rtsp / 00:1A:2B"></div>
    <div><label>设备类型</label><input id="d-dt" placeholder="如 监控摄像机"></div>
    <div><label>优先级(大优先)</label><input id="d-pr" type="number" value="0"></div>
    <div><label>启用</label><select id="d-en"><option value="1">启用</option><option value="0">停用</option></select></div>
    <div class="full"><label>说明</label><input id="d-note"></div>`, async ()=>{
    const data={name:$('#d-name').value,match_type:$('#d-mt').value,match_value:$('#d-mv').value,
      device_type:$('#d-dt').value,priority:+$('#d-pr').value||0,enabled:+$('#d-en').value,
      note:$('#d-note').value};
    const rr=id?await api('/api/rules/device/'+id,{method:'PUT',body:JSON.stringify(data)}).then(x=>x.json()):await jpost('/api/rules/device',data);
    if(rr.ok){ toast('已保存'); hideModal(); loadDevRules(); } else toast('失败');
  });
  if(id){ jget('/api/rules/device').then(rows=>{ const x=(rows||[]).find(z=>z.id===id); if(x){
    $('#d-name').value=x.name;$('#d-mt').value=x.match_type;$('#d-mv').value=x.match_value;
    $('#d-dt').value=x.device_type;$('#d-pr').value=x.priority;$('#d-en').value=String(x.enabled);$('#d-note').value=x.note; } }); }
};
window.delDevRule=async function(id){ if(!confirm('确认删除该规则？'))return;
  const r=await api('/api/rules/device/'+id,{method:'DELETE'}).then(x=>x.json()); toast(r.ok?'已删除':'失败'); if(r.ok)loadDevRules(); };
async function loadSegRules(){
  const rows=await jget('/api/rules/segment').catch(()=>[]);
  $('#seg-table tbody').innerHTML=rows.length?rows.map(r=>`<tr>
    <td>${r.enabled?'<span class="tag on">启用</span>':'<span class="tag un">停用</span>'}</td>
    <td>${esc(r.subnet)}</td><td>${esc(r.label)}</td><td>${esc(r.note)}</td>
    <td><button class="row-btn primary" onclick="editSegRule(${r.id})">编辑</button>
        <button class="row-btn danger" onclick="delSegRule(${r.id})">删</button></td></tr>`).join('')
    :'<tr><td colspan="5" class="empty">暂无网段规则</td></tr>';
}
window.editSegRule=function(id){
  showModal('网段规则', `<div><label>启用</label><select id="s-en"><option value="1">启用</option><option value="0">停用</option></select></div>
    <div><label>网段(CIDR)</label><input id="s-sub" placeholder="172.16.12.0/24"></div>
    <div><label>标签/房间</label><input id="s-label" placeholder="412房间"></div>
    <div class="full"><label>说明</label><input id="s-note"></div>`, async ()=>{
    const data={enabled:+$('#s-en').value,subnet:$('#s-sub').value,label:$('#s-label').value,note:$('#s-note').value};
    const rr=id?await api('/api/rules/segment/'+id,{method:'PUT',body:JSON.stringify(data)}).then(x=>x.json()):await jpost('/api/rules/segment',data);
    if(rr.ok){ toast('已保存'); hideModal(); loadSegRules(); } else toast('失败');
  });
  if(id){ jget('/api/rules/segment').then(rows=>{ const x=(rows||[]).find(z=>z.id===id); if(x){
    $('#s-en').value=String(x.enabled);$('#s-sub').value=x.subnet;$('#s-label').value=x.label;$('#s-note').value=x.note; } }); }
};
window.delSegRule=async function(id){ if(!confirm('确认删除？'))return;
  const r=await api('/api/rules/segment/'+id,{method:'DELETE'}).then(x=>x.json()); toast(r.ok?'已删除':'失败'); if(r.ok)loadSegRules(); };

/* ---------- 位置管理 ---------- */
function initLocations(){}
async function loadLocations(){
  const d=await jget('/api/locations').catch(()=>({tree:[]}));
  const tree=$('#loc-tree');
  if(!d.tree.length){ tree.innerHTML='<div class="empty">暂无层级，请添加</div>'; }
  else tree.innerHTML='<ul>'+renderTree(d.tree)+'</ul>';
  // 父级下拉
  const opts=[{id:0,name:'（顶级）'}];
  const walk=(ns,dpt)=>ns.forEach(n=>{ opts.push({id:n.id,name:'　'.repeat(dpt)+n.name}); walk(n.children,dpt+1); });
  walk(d.tree,0);
  $('#loc-parent').innerHTML=opts.map(o=>`<option value="${o.id}">${esc(o.name)}</option>`).join('');
}
function renderTree(nodes){
  return nodes.map(n=>`<li><span class="node"><span class="nm">${esc(n.name)}</span>
    <button class="row-btn" onclick="moveLoc(${n.id},'up')" title="上移">↑</button>
    <button class="row-btn" onclick="moveLoc(${n.id},'down')" title="下移">↓</button>
    <button class="row-btn primary" onclick="editLoc(${n.id})">编辑</button>
    <button class="row-btn danger" onclick="delLoc(${n.id})">删除</button></span>
    ${n.children.length?'<ul>'+renderTree(n.children)+'</ul>':''}</li>`).join('');
}
window.moveLoc=async function(id,dir){
  const r=await api('/api/locations/'+id+'/move',{method:'POST',body:JSON.stringify({dir})}).then(x=>x.json());
  if(r.ok) loadLocations(); else toast('失败');
};
window.editLoc=async function(id){
  const d=await jget('/api/locations').catch(()=>({tree:[]}));
  const flat=[];
  const walk=(ns,depth)=>ns.forEach(n=>{ flat.push({id:n.id,name:n.name,depth}); walk(n.children,depth+1); });
  walk(d.tree,0);
  // 递归查找节点（修正嵌套节点找不到/上级误判为顶级的问题）
  const findNode=(ns)=>{ for(const n of ns){ if(n.id===id) return n; const r=findNode(n.children||[]); if(r) return r; } return null; };
  const cur=findNode(d.tree||[]);
  const node=flat.find(x=>x.id===id);
  // 后代集合，禁止移动到其下
  const desc=[]; const collect=(n)=>{ (n.children||[]).forEach(c=>{ desc.push(c.id); collect(c); }); };
  collect(cur);
  const opts=[{id:0,name:'（顶级）'}].concat(flat.filter(o=>o.id!==id && !desc.includes(o.id))
    .map(o=>({id:o.id,name:'　'.repeat(o.depth)+o.name})));
  const node0=node||cur||{name:''};
  const parentNow = (cur&&cur.parent_id)||0;
  showModal('编辑位置节点', `<div class="full"><label>节点名称</label><input id="l-name" value="${esc(node0.name)}"></div>
    <div class="full"><label>上级节点</label><select id="l-parent">${opts.map(o=>`<option value="${o.id}" ${o.id===parentNow?'selected':''}>${esc(o.name)}</option>`).join('')}</select></div>
    <div class="hint">修改上级即可调整层级；删除节点时其子节点会上移一级。</div>`, async ()=>{
    const data={name:$('#l-name').value.trim(),parent_id:+$('#l-parent').value||0};
    const r=await api('/api/locations/'+id,{method:'PUT',body:JSON.stringify(data)}).then(x=>x.json());
    if(r.ok){ toast('已保存'); hideModal(); loadLocations(); } else toast(r.error||'保存失败');
  });
};
window.delLoc=async function(id){ if(!confirm('删除该层级？其子节点将上移一级，资产位置清空。'))return;
  const r=await api('/api/locations/'+id,{method:'DELETE'}).then(x=>x.json()); toast(r.ok?'已删除':'失败'); if(r.ok)loadLocations(); };
$('#loc-add') && ($('#loc-add').onclick=async()=>{ const nm=$('#loc-name').value.trim(); if(!nm){toast('请输入名称');return;}
  const r=await jpost('/api/locations',{name:nm,parent_id:+$('#loc-parent').value||0});
  if(r.ok){ $('#loc-name').value=''; toast('已添加'); loadLocations(); } else toast('失败'); });

/* ---------- 测绘 / 探活计划（共用） ---------- */
function initSchedules(){
  $('#sch-add').onclick=()=>editSchedule(null,'network_scan');
  $('#psch-add').onclick=()=>editSchedule(null,'asset_probe');
}
function _freqText(r){
  if(r.freq==='minutes') return '每 '+(r.interval_val||1)+' 分钟';
  if(r.freq==='hours') return '每 '+(r.interval_val||1)+' 小时';
  if(r.freq==='daily') return '每天 '+(r.time||'');
  if(r.freq==='weekly') return '每周'+['一','二','三','四','五','六','日'][(r.weekday||0)];
  if(r.freq==='monthly') return '每月'+(r.day||1)+'日';
  return r.freq||'';
}
async function loadSchedules(kind, tbodyId){
  const rows=(await jget('/api/schedules').catch(()=>[])).filter(r=>r.kind===kind);
  const tb=$('#'+tbodyId+' tbody');
  tb.innerHTML=rows.length?rows.map(r=>`
    <tr><td>${esc(r.name)}</td><td>${r.enabled?'<span class="tag on">启用</span>':'<span class="tag un">停用</span>'}</td>
      <td>${esc(r.subnet||'（全部资产）')}</td><td>${_freqText(r)}</td><td>${r.freq==='daily'?esc(r.time):''}</td>
      <td>${esc(r.next_run||'')}</td><td>${esc(r.last_run||'')}</td>
      <td><button class="row-btn primary" onclick="editSchedule(${r.id},'${kind}')">编辑</button>
          <button class="row-btn danger" onclick="delSch(${r.id})">删</button></td></tr>`).join('')
    :'<tr><td colspan="8" class="empty">暂无计划</td></tr>';
}
window.editSchedule=function(id,kind){
  kind=kind||'network_scan';
  const isProbe=kind==='asset_probe';
  const title=isProbe?'探活计划':'测绘计划';
  const subLabel=isProbe?'目标网段（留空=全部资产；支持 192.168.1.0/24、10.0.0.1-10.0.0.50、逗号分隔）'
                         :'目标网段（支持 192.168.1.0/24、10.0.0.1-10.0.0.50、逗号分隔）';
  const subPh=isProbe?'（留空=全部资产）172.16.12.0/24':'172.16.12.0/24,172.16.21.0/24';
  let freqHtml;
  if(isProbe){
    freqHtml=`<div><label>频率</label><select id="c-freq">
        <option value="minutes">每 N 分钟</option>
        <option value="hours">每 N 小时</option>
        <option value="daily">每天某时刻</option></select></div>
      <div id="c-iv-box"></div>
      <div id="c-time-box"><label>执行时刻</label><input id="c-time" type="time" value="02:00"></div>`;
  } else {
    freqHtml=`<div><label>频率</label><select id="c-freq">
        <option value="daily">每天</option><option value="weekly">每周</option><option value="monthly">每月</option></select></div>
      <div><label>执行时间</label><input id="c-time" type="time" value="02:00"></div>
      <div><label>周几(每周)</label><select id="c-wd">${[1,2,3,4,5,6,0].map(i=>`<option value="${i}">${['一','二','三','四','五','六','日'][i]}</option>`).join('')}</select></div>
      <div><label>日期(每月)</label><input id="c-day" type="number" min="1" max="28" value="1"></div>`;
  }
  showModal(title, `<div><label>名称</label><input id="c-name"></div>
    <div><label>启用</label><select id="c-en"><option value="1">启用</option><option value="0">停用</option></select></div>
    <div class="full"><label>${subLabel}</label><input id="c-sub" placeholder="${subPh}"></div>
    ${freqHtml}`, async ()=>{
    const freq=$('#c-freq').value;
    const data={kind,name:$('#c-name').value,enabled:+$('#c-en').value,subnet:$('#c-sub').value,freq,
      time:$('#c-time')?$('#c-time').value:'02:00',interval_val:($('#c-iv')?+$('#c-iv').value:1)||1};
    // 仅当对应控件存在时才读取（探活计划无 周几/日期 控件，避免取值报错导致保存失败）
    if($('#c-wd')) data.weekday=+$('#c-wd').value;
    if($('#c-day')) data.day=+$('#c-day').value;
    let rr;
    if(id){ rr=await api('/api/schedules/'+id,{method:'PUT',body:JSON.stringify(data)}).then(x=>x.json()); }
    else { rr=await jpost('/api/schedules',data); }
    if(rr.ok){ toast('已保存'); hideModal();
      loadSchedules('network_scan','sch-table'); loadSchedules('asset_probe','psch-table');
    } else toast('失败');
  });
  // 频率子控件：探活计划按 分钟/小时 显示间隔数值，按 每天某时刻 显示执行时刻
  const ivBox=$('#c-iv-box');
  const timeBox=$('#c-time-box');
  const renderFreq=()=>{ const v=$('#c-freq').value;
    ivBox.innerHTML = (isProbe && (v==='minutes'||v==='hours'))
      ? `<label>间隔数值（${v==='minutes'?'分钟':'小时'}）</label><input id="c-iv" type="number" min="1" value="1">` : '';
    if(timeBox) timeBox.style.display = (isProbe && v!=='daily') ? 'none' : 'block';
  };
  if($('#c-freq')){ $('#c-freq').onchange=renderFreq; renderFreq(); }
  if(id){ jget('/api/schedules').then(rows=>{ const x=(rows||[]).find(z=>z.id===id); if(x){
    $('#c-name').value=x.name;$('#c-en').value=String(x.enabled);$('#c-sub').value=x.subnet;
    if($('#c-freq')){ $('#c-freq').value=x.freq; renderFreq(); }
    if($('#c-time')) $('#c-time').value=x.time||'02:00';
    if($('#c-wd')) $('#c-wd').value=String(x.weekday);
    if($('#c-day')) $('#c-day').value=x.day;
    const iv=$('#c-iv'); if(iv) iv.value=x.interval_val||1;
  } }); }
};
window.delSch=async function(id){ if(!confirm('确认删除该计划？'))return;
  const r=await api('/api/schedules/'+id,{method:'DELETE'}).then(x=>x.json()); toast(r.ok?'已删除':'失败');
  if(r.ok){ loadSchedules('network_scan','sch-table'); loadSchedules('asset_probe','psch-table'); } };

/* ---------- 用户管理 ---------- */
function initUsers(){ $('#u-add').onclick=()=>editUser(null); }
async function loadUsers(){
  const rows=await jget('/api/users').catch(()=>[]);
  const me=($('#cur-user').textContent||'');
  $('#user-table tbody').innerHTML=rows.length?rows.map(r=>`
    <tr><td>${r.id}</td><td>${esc(r.username)}</td>
      <td>${r.role==='admin'?'<span class="tag on">管理员</span>':'<span class="tag">操作员</span>'}</td>
      <td>${esc(r.created_at||'')}</td>
      <td><button class="row-btn primary" onclick="editUser(${r.id})">编辑/改密</button>
          <button class="row-btn danger" onclick="delUser(${r.id},'${esc(r.username)}')">删除</button></td></tr>`).join('')
    :'<tr><td colspan="5" class="empty">暂无用户</td></tr>';
}
window.editUser=function(id){
  const isNew=!id;
  showModal(isNew?'新增用户':'编辑用户', `<div><label>用户名</label><input id="u-name" ${isNew?'':'disabled'}></div>
    <div><label>角色</label><select id="u-role"><option value="operator">操作员</option><option value="admin">管理员</option></select></div>
    <div class="full"><label>${isNew?'密码(必填)':'新密码(留空=不修改)'}</label><input id="u-pw" type="password"></div>
    <div class="hint">管理员可管理用户与系统；操作员仅可使用查询/测绘/探活等功能。</div>`, async ()=>{
    const username=$('#u-name').value.trim();
    const role=$('#u-role').value;
    const pw=$('#u-pw').value;
    if(isNew){
      if(!username||!pw){ toast('用户名和密码必填'); return; }
      const r=await jpost('/api/users',{username,password:pw,role});
      if(r.ok){ toast('已创建'); hideModal(); loadUsers(); } else toast(r.error||'失败');
    } else {
      if(!pw && role===''){ toast('无需修改'); return; }
      const data={role}; if(pw) data.password=pw;
      const r=await api('/api/users/'+id,{method:'PUT',body:JSON.stringify(data)}).then(x=>x.json());
      if(r.ok){ toast('已保存'); hideModal(); loadUsers(); } else toast(r.error||'失败');
    }
  });
  if(!isNew){ jget('/api/users').then(rows=>{ const x=(rows||[]).find(z=>z.id===id); if(x){
    $('#u-name').value=x.username;$('#u-role').value=x.role; } }); }
};
window.delUser=async function(id,username){ if(!confirm('确认删除用户「'+username+'」？'))return;
  const r=await api('/api/users/'+id,{method:'DELETE'}).then(x=>x.json());
  toast(r.ok?'已删除':(r.error||'失败')); if(r.ok) loadUsers(); };

/* ---------- 报告 ---------- */
function initReports(){
  $$('.report-card button').forEach(b=>b.onclick=()=>{
    const r=b.dataset.r;
    const a=document.createElement('a'); a.href='/api/reports/'+r; a.download=''; document.body.appendChild(a); a.click(); a.remove();
    toast('正在导出…');
  });
}

/* ---------- 日志 ---------- */
function initLogs(){ $('#log-refresh').onclick=()=>loadLogs($('#log-kind').value);
  $('#log-kind').onchange=()=>loadLogs($('#log-kind').value); }
async function loadLogs(kind){
  kind=kind||'operation';
  const rows=await jget('/api/logs?kind='+kind+'&limit=300').catch(()=>[]);
  const headMap={operation:['时间','用户','动作','对象','详情'],login:['时间','用户','IP','结果','详情'],
    run:['时间','级别','消息'],probe:['时间','资产ID','IP','状态','详情']};
  const cols=headMap[kind]||['时间','详情'];
  $('#log-table thead tr').innerHTML=cols.map(c=>`<th>${c}</th>`).join('');
  $('#log-table tbody').innerHTML=rows.length?rows.map(r=>`<tr>${cols.map(()=>'').map((_,i)=>`<td>${esc(Object.values(r)[i+1])}</td>`).join('')}</tr>`).join('')
    :'<tr><td colspan="'+cols.length+'" class="empty">暂无日志</td></tr>';
}

/* ---------- 弹窗通用 ---------- */
function showModal(title, bodyHtml, onOk){
  $('#modal-title').textContent=title; $('#modal-body').innerHTML=bodyHtml;
  $('#modal').classList.remove('hidden');
  $('#modal-ok').onclick=()=>onOk&&onOk();
}
function hideModal(){ $('#modal').classList.add('hidden'); }
$('#modal-x').onclick=hideModal; $('#modal-cancel').onclick=hideModal;

/* 启动 */
boot();
