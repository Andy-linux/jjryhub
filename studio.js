'use strict';
const $=id=>document.getElementById(id);
const el=(tag,text='',cls='')=>{const n=document.createElement(tag);n.className=cls;n.textContent=text;return n};
const icons={
 grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',flow:'M3 9h6v6H3z M15 3h6v6h-6z M15 15h6v6h-6z M9 12h3V6h3 M12 12v6h3',compare:'M9 4H4v16h5 M15 4h5v16h-5 M12 2v20',user:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21v-1a8 5 0 0 1 16 0v1',
 plus:'M12 4v16M4 12h16',history:'M3 11a9 9 0 1 1 2 7 M3 5v6h6 M12 7v5l3 2',help:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4 3c-1 .5-1 1-1 2 M12 17h.01',upload:'M4 15v5h16v-5M12 16V3m-5 5 5-5 5 5',search:'M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0ZM16 16l5 5',list:'M8 5h13 M8 12h13 M8 19h13M3 5h.3M3 12h.3M3 19h.3',
 left:'M20 12H4m7-7-7 7 7 7',right:'M4 12h16m-7-7 7 7-7 7',undo:'M9 5 3 11l6 6M3 11h11q7 0 7 8',expand:'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',close:'M6 6l12 12M18 6 6 18',star:'M12 2l3.2 6.5L22 9.6l-5 4.9 1.2 7-6.2-3.4-6.2 3.4 1.2-7-5-4.9 6.8-1.1z',file:'M6 2h8l5 5v15H5V2zM14 2v6h5M9 13h6M9 17h4',album:'M3 6h7l2 2h9v12H3z M3 6V4h6l2 2',photo:'M3 4h18v16H3z M3 17l5-5 4 4 3-3 6 6 M16 9h.1',tag:'M3 3h8l10 10-8 8L3 11z M8 8h.1',
 check:'M4 12l5 5L20 6',replace:'M4 7h16l-4-4M20 17H4l4 4',filter:'M3 4h18L14 13v6l-4 2v-8z',download:'M4 16v4h16v-4M12 3v12m-5-5 5 5 5-5',share:'M9 5H4v15h15v-5 M11 13 21 3M14 3h7v7',eye:'M2 12Q12-3 22 12Q12 27 2 12 M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',agent:'M3 4h18v13H9l-5 4v-4H3z M7 9h10M7 13h6',panel:'M3 4h18v16H3zM15 4v16'};
function icon(name){const ns='http://www.w3.org/2000/svg',s=document.createElementNS(ns,'svg'),p=document.createElementNS(ns,'path');for(const [k,v] of Object.entries({viewBox:'0 0 24 24',class:'ic',stroke:'currentColor','stroke-width':1.6,'stroke-linecap':'round','stroke-linejoin':'round',fill:'none','aria-hidden':'true'}))s.setAttribute(k,v);p.setAttribute('d',icons[name]);s.append(p);return s}
function decorate(root){root.querySelectorAll('[data-icon]').forEach(n=>n.prepend(icon(n.dataset.icon)))}
decorate(document);
const guest={id:'sample',name:'午后静物',example:true};
const app={asset:guest,rows:[],token:'',state:null,tab:'library',picked:new Set(),stars:new Set(),key:0,filter:'all',multi:false,mode:'guide',history:[],turns:[],pending:null,scope:'all',lastTicket:null};
const types={entity:'物品',image:'整图',composition:'组合',relation:'关系'};
const names={match:'包含文字',exact:'整条相同',category:'追加品类',select:'素材',kinds:'提取标签',linked:'筛选关联',glossary:'统一名称',limit:'限制条数',exclude:'排除描述',sink:'输出'};
const modes={guide:'体验示例',local:'历史方案',kt:'KT Agent',mcp:'MCP Agent',agent:'MCP Agent',owner:'手动',sample:'示例'};
let plan=null,branch='',nodeId='',sampleLine,scale=1,busy=false,timer,watching=false;
const undoStack=[];
const threadNav=document.documentElement.classList.contains('threads');
let editNode='';
const demo=()=>app.asset.id==='sample';
const button=(s,fn,cls='',ico='')=>{const b=el('button',s,cls);b.type='button';if(ico)b.prepend(icon(ico));b.onclick=()=>task(fn);return b};
function tool(name,tip,fn,cls=''){const b=button('',fn,cls,name);b.title=tip;b.setAttribute('aria-label',tip);return b}
function wire(id,fn){$(id).onclick=()=>task(fn)}
function toast(s){clearTimeout(timer);$('toast').hidden=false;$('toast').textContent=s;timer=setTimeout(()=>$('toast').hidden=true,3600)}
async function task(fn){
  if(busy)return;
  let release;busy=new Promise(resolve=>{release=resolve});$('errors').textContent='';
  try{await fn()}catch(e){if($('modal').open)$('errors').textContent=e.message;else toast(e.message)}
  finally{busy=false;release()}
}
function modal(title,wide=false){const d=$('modal');$('modalTitle').textContent=title;$('body').replaceChildren();$('errors').textContent='';d.className=wide?'wider':'';if(!d.open)d.showModal();return $('body')}
const closeDialog=()=>$('modal').close();$('dismiss').onclick=closeDialog;
$('modal').onclose=()=>{if(!$('modal').open)$('body').replaceChildren()};
function choice(title,hint,ico,fn){const b=button('',fn,'choice',ico),d=el('div');d.append(el('b',title),el('small',hint));b.append(d);return b}
function confirmBox(title,prompt,label,fn){modal(title).append(el('p',prompt),button(label,fn,'primary full'),button('取消',closeDialog,'full'))}
async function api(path,data,method,blob=false){
  const upload=data instanceof FormData,headers=upload?{}:{'Content-Type':'application/json'};if(app.token&&!window.site)headers.Authorization='Bearer '+app.token;
  const r=await fetch(path,{method:method||(data?'POST':'GET'),headers,body:upload?data:data?JSON.stringify(data):undefined}).catch(()=>{throw Error('未收到本机服务回执，请先核对记录再重试。')});
  if(!r.ok){if(r.status===401&&(window.site?app.token:app.state))location.reload();const d=await r.json().catch(()=>({}));
    if(r.status===404&&['/flow/sample','/media/source'].includes(path))throw Error('当前服务不支持此功能，请重启新版工作台。');
    const reason=d.errors?.map(x=>x.message).join(' · ')||(typeof d.detail==='string'?d.detail:'请求未完成，请检查输入和工作区。');
    const wait=r.headers.get('Retry-After');throw Object.assign(Error(reason+(wait?` 请在 ${wait} 秒后再试。`:'')),{status:r.status,retryAfter:Number(wait),reason})}
  return blob?r.blob():r.json();
}
async function sync(){
  const s=await api('/state');if(s.role!=='owner')throw Error('请用 WEB 凭证进入。');
  if(window.site?.pilot&&app.state&&s.user.space!==app.state.user.space){location.reload();throw Error('登录账户已切换。')}
  app.state=s;if(window.site?.pilot)site.setPoints(s.wallet.available,s.wallet.held);return s
}
const titleOf=r=>r.key===String(r.line)?'素材 '+r.line:r.key;
const keywords=r=>r.items.filter(x=>x.kind==='entity').map(x=>x.text);
const starKey=i=>app.asset.id+':'+i;
const indexOf=line=>app.rows.findIndex(r=>r.line===line);
function image(i){
  const p=el('span','','photo');
  const row=app.rows[i];
  if(row?.media){
    const unavailable=()=>{p.classList.add('offline');p.prepend(el('span','预览不可用'))};
    if(row.preview){const img=el('img');img.src=row.preview;img.alt=titleOf(row);img.onerror=()=>{img.remove();unavailable()};p.append(img)}
    else unavailable();
  }
  else if(app.asset.example&&i>=0&&i<9){const a=el('span','','art');a.style.setProperty('--x',[.2,50,99.8][i%3]+'%');a.style.setProperty('--y',[.2,50,99.8][Math.floor(i/3)]+'%');p.append(a)}
  else{p.classList.add('placeholder');p.append(icon('file'),el('span',app.rows[i]?.items[0]?.text?.slice(0,65)||'无标注'))}
  return p;
}
function showPhoto(i){
  mediaDialog(i)
}
function visible(){const s=$('q').value.trim().toLowerCase();return app.rows.flatMap((r,i)=>{
  const match=app.filter==='all'||(app.filter==='star'?app.stars.has(starKey(i)):app.filter==='changed'?app.changed?.has(i):app.filter==='incomplete'?r.media&&r.media.gbc_state!=='complete':!keywords(r).length);
  return match&&(!s||[titleOf(r),...r.items.map(x=>x.text)].some(t=>t.toLowerCase().includes(s)))?[i]:[]
})}
const selected=()=>window.site?[...app.picked].sort((a,b)=>a-b):visible().filter(i=>app.picked.has(i));
const scopeItems=()=>app.picked.size?selected():visible();
function resetSelection(){app.picked.clear();app.multi=false;app.key=visible()[0]??0}
function search(s='',filter='all'){$('q').value=s;app.filter=filter;if(!window.site||!app.picked.size)resetSelection();$('surface').scrollTop=0;show('library')}
function nav(){
  $('spaceName').textContent=app.token?'个人工作区':'本地试用';$('spaceHint').textContent=app.token?`可用额度 ${app.state.remaining} 张`:'示例素材';
  if(!window.site)$('account').replaceChildren(icon('user'),el('span',app.token?'我的工作区':'连接工作区'));
  const filters=$('filters');filters.replaceChildren();
  for(const [id,text,ico,count] of [['all','全部素材','grid',app.rows.length],['star','本次收藏','star',app.rows.filter((_,i)=>app.stars.has(starKey(i))).length],['empty','缺少标签','tag',app.rows.filter(r=>!keywords(r).length).length]]){
    const b=button(text,()=>search('',id),'entry'+(app.filter===id?' active':''),ico);b.append(el('small',count));filters.append(b)
  }
  if(app.rows.some(r=>r.media)){
    const b=button('底标未完成',()=>search('','incomplete'),'entry'+(app.filter==='incomplete'?' active':''),'filter');
    b.append(el('small',app.rows.filter(r=>r.media&&r.media.gbc_state!=='complete').length));filters.append(b)
  }
  if(plan){const b=button('有改动',()=>search('','changed'),'entry'+(app.filter==='changed'?' active':''),'compare');b.append(el('small',app.changed.size));filters.append(b)}
  const groups=$('collections');groups.replaceChildren();
  for(const a of [guest,...(app.state?.assets||[])]){const b=button('',()=>openCollection(a),'entry'+(app.asset.id===a.id?' current':''),'album');b.append(el('span',a.name+(a===guest?' · 示例':a.generated?' · 复看':'')));b.title=a.name;groups.append(b)}
  const tags=$('tagIndex');tags.replaceChildren();
  const counts=new Map();for(const r of app.rows)for(const t of new Set(keywords(r)))counts.set(t,(counts.get(t)||0)+1);
  for(const [t,n] of [...counts].sort((a,b)=>b[1]-a[1]).slice(0,10)){
    const b=button('',()=>search($('q').value===t?'':t),'entry'+($('q').value===t?' active':''),'tag');b.append(el('span',t),el('small',n));tags.append(b)
  }
  if(!tags.children.length)tags.append(el('small','暂无物品标签'));
  $('remove').hidden=demo();$('album').textContent=app.asset.name+'  ▾';
}
function gallery(){
  app.changed=new Set(plan&&!plan.scratch?diffRows().filter(r=>r.change).map(r=>r.i):[]);
  nav();const view=visible(),grid=$('grid');grid.replaceChildren();
  for(const i of view){const r=app.rows[i],b=el('button','','asset'),photo=image(i),name=el('span','','caption');b.dataset.i=i;b.setAttribute('aria-label',titleOf(r));
    name.append(el('span',titleOf(r)),el('small',String(i+1).padStart(2,'0')));b.append(photo,name);
    if(r.media){const status=el('small',baseline(r),'baseline '+r.media.gbc_state);name.lastChild.replaceWith(status);b.title=titleOf(r)+' · '+status.textContent}
    if(app.stars.has(starKey(i)))photo.append(icon('star'));
    if(app.changed.has(i)){const dot=el('span','','changedDot');dot.title='当前预览有改动';photo.append(dot)}
    const mark=el('span','','selectedMark');mark.append(icon('check'));photo.append(mark);
    b.onclick=e=>{if(!busy)choose(i,e)};b.ondblclick=()=>showPhoto(i);
    b.oncontextmenu=e=>{e.preventDefault();if(!app.picked.has(i))choose(i,{});$('ask').focus()};grid.append(b)
  }
  $('noMatch').hidden=!!view.length;$('number').textContent=view.length+' 项';$('all').disabled=!view.length&&(!window.site||!app.picked.size);
  selectionUI()
}
function choose(i,e){
  if(e.shiftKey){const vis=visible(),a=Math.max(0,vis.indexOf(app.key)),b=vis.indexOf(i);app.picked=new Set(vis.slice(Math.min(a,b),Math.max(a,b)+1))}
  else if(e.ctrlKey||e.metaKey||app.multi){app.picked.has(i)?app.picked.delete(i):app.picked.add(i);app.key=i}
  else if(app.picked.size===1&&app.picked.has(i)){showPhoto(i);return}
  else{app.picked=new Set([i]);app.key=i}
  $('details').scrollTop=0;selectionUI();
  if(innerWidth<=680){$('grid').querySelector(`[data-i="${i}"]`)?.scrollIntoView({block:'nearest'});if(!app.multi&&!app.picking&&!e.shiftKey&&app.picked.size===1)mediaDialog(i)}
}
function selectionUI(){
  for(const b of $('grid').children){const picked=app.picked.has(+b.dataset.i);b.classList.toggle('picked',picked);b.setAttribute('aria-pressed',String(picked))}
  $('pick').classList.toggle('active',app.multi||!!app.picking);$('pick').textContent=app.picking?'回到对话':app.multi?'完成':'多选';$('all').textContent=app.picked.size?'取消选择':!window.site?'全选':app.filter!=='all'||$('q').value.trim()?'全选可见':'全选本批';
  const indices=selected(),side=$('inspector'),next=$('next');side.replaceChildren();next.replaceChildren();
  $('stage').classList.toggle('inspect',!!indices.length);
  if(indices.length){
    const i=indices.includes(app.key)?app.key:indices[0],r=app.rows[i],head=el('div','','bar');
    const starred=indices.every(j=>app.stars.has(starKey(j)));
    head.append(el('span',indices.length>1?`已选 ${indices.length} 项`:'详细信息','label'),tool('star',starred?'取消收藏':'收藏',()=>{for(const j of indices)starred?app.stars.delete(starKey(j)):app.stars.add(starKey(j));app.picked=new Set(selected());gallery()},starred?'on':''),tool('close','清空选择',()=>{resetSelection();selectionUI()}));side.append(head);
    if(indices.length>1)side.append(filmstrip(indices,j=>{app.key=j;selectionUI()},i));
    inspectMedia(i,side);
    if(indices.length>1)next.append(el('small',`需求将作用于 ${indices.length} 项，不只当前预览。`));

  }
  if(window.site)renderBatch();
  dock()
}
function filmstrip(items,fn,picked){const strip=el('div','','film');for(const i of items){const b=button('',()=>fn(i),picked===i?'active':'');b.title=titleOf(app.rows[i]);b.setAttribute('aria-label',b.title);b.append(image(i));strip.append(b)}return strip}
// Page-local navigation only. Never retain a row, blob URL, graph or composer
// in a bookmark. The selected conversation already owns the text and draft.
const batchBookmarks=new Map();
let currentBatch=null;
function bookmarkBatch(){
  if(!currentBatch||currentBatch.group!==chatGroup())return;
  const lines=scopeItems().map(i=>app.rows[i].line),key=scopeKey(lines);
  const cur=views.get(key),pipeline=cur?.plan.pipeline;
  batchBookmarks.set(currentBatch.group,{
    digest:currentBatch.digest,lines,picked:!!app.picked.size,keyLine:app.rows[app.key]?.line,
    pipeline,cursor:pipeline?versionCursors.get(pipeline):null
  })
}
async function loadAsset(asset,entry=''){
  const fresh=threadNav&&entry==='upload';
  if(!fresh&&asset.id===app.asset.id&&app.rows.length){show('library');return}
  const payload=await api(asset.id==='sample'?'/examples':'/asset/'+asset.id+'/items');
  const rows=payload.rows;if(asset.id==='sample')app.ktAvailable=payload.kt_enabled;
  let batch=null,saved,restored;
  if(threadNav&&asset.id!=='sample'){
    const group=JSON.stringify([app.state.space,asset.id,app.state.kt_enabled?'kt':'guide']);
    const source=rows.map(r=>[r.line,r.key,r.items,r.media?.sha]);
    const data=new TextEncoder().encode(JSON.stringify(source));
    const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',data))).join('.');
    batch={group,digest};
    saved=entry==='collection'?batchBookmarks.get(group):null;
    if(saved&&saved.digest!==digest)throw Error('素材内容已变化，未恢复旧流程。请刷新后重新选择。');
    if(saved?.pipeline){
      restored=await api('/pipeline/'+saved.pipeline);
      if(restored.asset.id!==asset.id||restored.pipeline!==saved.pipeline||!sameScope(planLines(restored),saved.lines))
        throw Error('上次流程与当前素材不一致，未切换。')
    }
  }
  // Fetch with the workspace credential, never embed credentials in image URLs.
  await Promise.all(rows.map(async r=>{
    if(!r.media)return;
    try{r.preview=URL.createObjectURL(await api(`/media/${asset.id}/preview/${r.line}`,null,'GET',true))}
    catch{r.preview=null} // A missing preview must not hide the rest of the batch.
  }));
  bookmarkBatch();currentBatch=batch;
  for(const row of app.rows)if(row.preview)URL.revokeObjectURL(row.preview);
  views.clear();versionCursors.clear();objects.clear();$('details').scrollTop=0;
  sampleLine=null;editNode='';
  app.asset=asset;app.rows=rows;plan=null;branch=nodeId='';undoStack.length=0;app.turns=[];app.history=[];
  $('ask').value='';$('transcript').hidden=true;$('reply').hidden=true;if(demo())app.mode='guide';else if(window.site)app.mode=app.state.kt_enabled?'kt':'guide';app.picking=false;clearBrief();app.picked.clear();
  if(fresh){
    batchBookmarks.delete(batch.group);
    const c=newThread(rows.map(r=>r.line));selectedChat.set(c.scope,c)
  }
  if(saved){
    // A former filtered subset is restored by exact line, not a stale search string.
    if(saved.picked||saved.lines.length!==rows.length)app.picked=new Set(saved.lines.map(indexOf));
    app.key=Math.max(0,indexOf(saved.keyLine));app.multi=false;
    if(restored){
      versionCursors.set(saved.pipeline,saved.cursor);
      activate(restored,'','',false)
    }
  }
  search()
}
function show(tab){
  window.site?.workspace();
  if(tab==='chat')return enterChat();
  $('lobby').hidden=true;$('details').hidden=false;$('chatTab').classList.remove('active');
  if($('dock').parentElement!==$('stage'))$('stage').append($('dock'));
  if(tab!==app.tab)editNode='';
  app.tab=tab;const lib=tab==='library';if(!lib)app.picking=false;$('stage').className=lib?'':'studio inspect';
  $('library').hidden=$('libraryRail').hidden=!lib;$('middle').hidden=lib;
  $('examples').hidden=tab!=='graph';$('middle').classList.toggle('reviewing',tab==='result');
  $('libraryTab').classList.toggle('active',lib);$('graphTab').classList.toggle('active',!lib);
  $('resultTab').disabled=!!plan?.scratch;
  $('graphPanel').hidden=tab!=='graph';$('review').hidden=tab!=='result';$('undo').hidden=!undoStack.length;
  $('resultTab').replaceChildren(icon(tab==='graph'?'compare':'flow'),document.createTextNode(tab==='graph'?'查看结果':'流程'));
  $('q').parentElement.hidden=!lib;
  if(lib){$('reply').hidden=true;gallery();return}
  const trial=trialNames.get(plan.pipeline);
  $('source').textContent=trial?`${trial} · ${plan.stats.images} 项  /  预置流程`:`${app.asset.name}  /  ${plan.stats.images} 项`;
  $('details').scrollTop=0;
  if(tab==='graph')focusStep(nodeId,!sampleLine,true);else results()
}
const nodes=()=>new Map(plan.graph.nodes.map(n=>[n.id,n]));
const pathFor=id=>plan.paths.find(p=>p.sink===id).nodes;
function present(p,sink='',focus='',remember=true){
  activate(p,sink,focus,remember);
  if(sink&&focus&&remember)rememberCursor(nodes().get(nodeId).type!=='select');
  show('graph')
}
async function openGraph(){
  return restoreGraph()
}
function branchName(id){
  if(plan.quality&&plan.sinks.some(s=>s.id===id))return laneName(plan,id);
  const label=s=>{const n=nodes().get(pathFor(s.id).at(-2));if(n.type==='category')return n.params.value+' · 候选';if(n.type==='match'||n.type==='exact')return names[n.type];if(n.type==='kinds')return n.params.keep.map(t=>types[t]).join('、')+'标签';return ({select:'原始内容',glossary:'统一命名',exclude:'过滤后',limit:'精简版',linked:'关联内容'})[n.type]||'结果'};
  const labels=plan.sinks.map(label),rank=plan.sinks.findIndex(s=>s.id===id),s=labels[rank];return labels.filter(t=>t===s).length>1?s+' '+(rank+1):s;
}
function nodeTitle(n){return n.type==='sink'?'输出 · '+branchName(n.id):names[n.type]}
function caption(n){const p=n.params;switch(n.type){case 'select':return `${app.asset.name} · ${plan.stats.images} 项`;case 'kinds':return p.keep.map(k=>types[k]).join('、');case 'exact':case 'match':return p.terms.join('、');case 'category':return p.terms.join('、')+' → '+p.value;case 'exclude':return p.terms.join('、');case 'linked':return '指向 '+p.to;case 'glossary':return Object.entries(p.map).map(([a,b])=>a+' → '+b).join('，');case 'limit':return '每张最多 '+p.per_image+' 条';case 'sink':return plan.shared.includes(n.id)?'已共享':'预览结果'}}
function focusStep(id,restart=false,fit=false){
  if(id!==nodeId)editNode='';
  if(!pathFor(branch).includes(id))branch=plan.paths.find(p=>p.nodes.includes(id)).sink;
  nodeId=id;const n=nodes().get(id),data=plan.inspection[id],parent=plan.graph.edges.find(e=>e.to===id)?.from;
  const hasSample=data.samples.some(s=>s.line===sampleLine);
  if(!hasSample||(restart&&!threadNav&&!objectFocus(indexOf(sampleLine))))sampleLine=data.affected[0]??data.samples[0].line;
  $('graphPanel').querySelector('.editStep')?.remove();
  const i=indexOf(sampleLine),side=$('inspector'),next=$('next');side.replaceChildren(el('small','当前步骤','label'),el('h2',nodeTitle(n)),el('p',caption(n)));
  const hero=button('',()=>showPhoto(i),'hero');hero.append(annotatedPhoto(i,'graph').frame);hero.title='查看原始标注';side.append(hero,el('h3',titleOf(app.rows[i])),el('small',`${data.total} 条描述　/　${data.affected.length} 项变化`));
  const obj=objectFocus(i);if(obj){
    const hit=plan.results[branch].find(r=>r.line===sampleLine)?.annotations.filter(a=>a.vertex===obj.vertex&&a.kind===obj.kind)||[];
    const label=el('div','','objectNote');label.append(el('small','所选对象 · 当前分支输出'),el('span',hit.length?hit.map(a=>a.text).join(' · '):'此分支未保留此对象'));side.append(label)
  }
  next.replaceChildren();
  if(plan.scratch)next.append(el('p','说一句想要的结果，即可生成草稿。'));
  else if(demo()||plan.approved)next.append(button(`导出 · ${branchName(branch)}`,()=>download(false),'outline full','download'));
  else next.append(el('small','当前为草稿，可在结果中确认导出。'));
  $('stepTitle').textContent=nodeTitle(n)+' · '+(data.affected.length?data.affected.length+' 项有变化':'样本');
  $('graphExpand').onclick=()=>showPhoto(i);
  $('strip').replaceChildren(filmstrip(data.samples.map(s=>indexOf(s.line)),j=>{sampleLine=app.rows[j].line;focusStep(nodeId)},i));
  const a=plan.inspection[parent||id].samples.find(s=>s.line===sampleLine),b=data.samples.find(s=>s.line===sampleLine);
  const lost=a.sample.slice(),kept=[],added=[];
  for(const text of b.sample){const at=lost.indexOf(text);if(at<0)added.push(text);else{kept.push(text);lost.splice(at,1)}}
  const diff=$('delta');diff.replaceChildren();
  for(const [list,label,cls] of [[lost,'移除','removed'],[added,'新增','added'],[kept,'保留','kept']]){
    if(!list.length)continue;const d=el('div');d.append(el('small',label+' · '+list.length));for(const text of list)d.append(el('span',text,'diff '+cls));diff.append(d)
  }
  if(!diff.childElementCount)diff.append(el('small',n.type==='sink'&&directProof()?verdict(checkLane(plan,id),sampleLine)[1]:'无匹配内容'));
  $('fold').textContent=`${plan.stats.images} 项 · ${plan.sinks.length} 个输出`;
  if(threadNav&&!plan.scratch&&n.type!=='select'){
    const amend=button(n.type==='sink'?'仅改这一路':'改这一步',()=>{
      editNode=id;dock();$('ask').focus()
    },'editStep');
    if(plan.paths.filter(p=>p.nodes.includes(id)).length>1)amend.textContent='改共用步骤';
    $('fold').before(amend)
  }
  const selectedLane=restart&&!fit?plan.paths.filter(p=>p.nodes.includes(id)).length===1&&n.type!=='select':undefined;
  rememberCursor(selectedLane);dock();draw(fit)
}
function draw(fit=false){
  if(!plan||app.tab!=='graph')return;
  const vp=$('viewport'),root=$('graph'),active=pathFor(branch),pos=new Map();root.replaceChildren();
  // Sink order defines labels, not geometry. Each node has one parent, so
  // group paths by common prefixes before centring parents over their leaves.
  const order=new Map();
  for(const path of plan.paths)for(const id of path.nodes)if(!order.has(id))order.set(id,order.size);
  const paths=plan.paths.slice().sort((a,b)=>{
    const i=a.nodes.findIndex((id,i)=>id!==b.nodes[i]);
    return i<0?0:order.get(a.nodes[i])-order.get(b.nodes[i])
  });
  const mobile=innerWidth<=680,levels=Math.max(...paths.map(p=>p.nodes.length))-1;
  const w=levels*216+222,h=paths.length*138+22;
  if(fit)scale=Math.max(.68,Math.min(1.12,(vp.clientWidth-8)/w,(vp.clientHeight-8)/h));
  const canvas=el('div','','canvas');root.append(canvas);
  root.style.width=mobile?'':w*scale+'px';root.style.height=mobile?'':h*scale+'px';
  if(!mobile)canvas.style.cssText=`width:${w}px;height:${h}px;transform:scale(${scale})`;
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
  if(!mobile){svg.setAttribute('width',w);svg.setAttribute('height',h);canvas.append(svg)}
  const visit=mobile?[...new Set(paths.flatMap(p=>p.nodes))].map(id=>nodes().get(id)):plan.graph.nodes;
  for(const n of visit){
    const inPaths=paths.flatMap((p,i)=>p.nodes.includes(n.id)?[i]:[]),depth=paths[inPaths[0]].nodes.indexOf(n.id);
    const x=23+(n.type==='sink'?levels:depth)*216,y=29+(inPaths[0]+inPaths.at(-1))*69;pos.set(n.id,[x,y]);
    const d=plan.inspection[n.id],b=button('',()=>focusStep(n.id,true),`step ${n.type}${n.id===nodeId?' sel':''}${active.includes(n.id)?'':' muted'}`);
    b.dataset.step=n.type;b.dataset.node=n.id;b.title=nodeTitle(n)+' · '+caption(n);b.setAttribute('aria-pressed',String(nodeId===n.id));
    if(!mobile){b.style.left=x+'px';b.style.top=y+'px'}
    const top=el('div','','row');top.append(icon(({select:'photo',kinds:'filter',glossary:'replace',sink:'download'})[n.type]||'flow'),el('b',nodeTitle(n)));
    b.append(top,el('span',caption(n)),el('small',n.type==='sink'||n.type==='select'?d.total+' 条描述':d.affected.length+' 项变化'));
    if(n.type==='sink'&&plan.quality){
      const q=checkLane(plan,n.id);
      b.lastChild.textContent=q.direct?`有输出 ${q.usable}/${q.total} · 本项${verdict(q,sampleLine)[1]}`:`格式符合 ${q.usable}/${q.total} · 缺件 ${q.reasons.missing.count}`
    }
    if(mobile&&paths.length>1)b.append(el('small',inPaths.length===paths.length?'共用步骤':inPaths.map(i=>laneCode(plan,paths[i].sink)).join('、')+' 路'));
    canvas.append(b)
  }
  if(mobile){
    root.querySelector('.sel').scrollIntoView({block:'nearest',inline:'nearest'});
    return
  }
  for(const {from,to} of plan.graph.edges){
    const [x,y]=pos.get(from),[a,b]=pos.get(to),m=x+196,e=document.createElementNS(ns,'path');
    e.setAttribute('d',`M${x+176} ${y+51} H${m} V${b+51} H${a}`);if(active.includes(to))e.classList.add('hot');
    e.onclick=()=>task(()=>focusStep(to,true));svg.append(e)
  }
  $('fit').textContent=Math.round(scale*100)+'%';
  if(fit){const [x,y]=pos.get(nodeId);vp.scrollLeft=Math.max(0,(x+88)*scale-vp.clientWidth/2);vp.scrollTop=Math.max(0,(y+51)*scale-vp.clientHeight/2)}
}
function diffRows(){
  const first=plan.sinks[0].id;
  return plan.results[branch].map(r=>{
    const i=indexOf(r.line),base=first===branch?app.rows[i].items:plan.results[first].find(x=>x.line===r.line).annotations;
    const before=base.map(x=>x.text),after=r.annotations.map(x=>x.text),lost=before.slice(),added=[];
    for(const s of after){const j=lost.indexOf(s);if(j<0)added.push(s);else lost.splice(j,1)}
    return {...r,i,lost,added,after,change:!!(lost.length||added.length||before.some((t,j)=>t!==after[j]))};
  })
}
// Quality is computed by the same backend as the work package. The format
// switch changes the question we ask, never the graph or its frozen inputs.
const formats=new WeakMap();
function formatOf(p,id){return formats.get(p)?.get(id)||p.quality[id].suggested||'tags'}
// Multi-turn exports contain the sink annotations, not the cleaned package preview.
const directProof=()=>threadNav&&!demo()&&!beforeTrial&&!!plan?.quality;
function outputPath(p,id){
  const byId=new Map(p.graph.nodes.map(n=>[n.id,n]));
  const path=p.paths.find(s=>s.sink===id).nodes.map(k=>byId.get(k));
  const filters=path.filter(n=>n.type==='kinds');
  const kinds=filters.length?Object.keys(types).filter(k=>filters.every(n=>n.params.keep.includes(k))):null;
  const search=path.findLast(n=>n.type==='exact'||n.type==='match');
  return {path,kinds,search}
}
function checkLane(p,id){
  if(!directProof())return p.quality[id][formatOf(p,id)];
  const {path,kinds,search}=outputPath(p,id),rows=p.results[id],lines=[],statuses=new Map(),empty=new Map();
  for(const {line,annotations} of rows){
    if(annotations.length){lines.push(line);statuses.set(line,['ok',`${annotations.length} 条标注`]);continue}
    const source=app.rows[indexOf(line)].items;
    // Use the actual first empty step, not a reimplementation of matching.
    const stop=path.find(n=>p.inspection[n.id].samples.find(s=>s.line===line)?.count===0);
    const reason=!source.length?'缺原标注':kinds&&!source.some(a=>kinds.includes(a.kind))?'缺类型':
      search&&['exact','match','kinds'].includes(stop?.type)?'未命中':'筛选后为空';
    statuses.set(line,[reason.startsWith('缺')?'gap':'fix',reason]);empty.set(reason,(empty.get(reason)||0)+1)
  }
  return {direct:true,lines,usable:lines.length,total:rows.length,statuses,empty}
}
function laneCode(p,id){return String.fromCharCode(65+p.sinks.findIndex(s=>s.id===id))}
function laneName(p,id){
  const code=laneCode(p,id);
  if(!directProof())return code+' · '+(formatOf(p,id)==='tags'?'训练标签':'整图文案');
  // Only fixed labels, never terms, node ids or arbitrary graph values, enter filenames.
  const {kinds:chosen,search}=outputPath(p,id);
  const kinds=chosen??[...new Set(p.results[id].flatMap(r=>r.annotations.map(a=>a.kind)))];
  const label=kinds.length===1&&Object.hasOwn(types,kinds[0])?types[kinds[0]]:kinds.length?'混合':'原样';
  return `${p.sinks.findIndex(s=>s.id===id)+1} · ${code} · ${label}${search?.type==='exact'?'精确':search?'包含':''}`
}
function verdict(q,line){
  if(q.direct)return q.statuses.get(line);
  if(q.lines.includes(line))return ['ok','符合格式'];
  if(q.reasons.missing.lines.includes(line))return ['gap','缺件'];
  if(q.repairable.lines.includes(line))return ['fix','重复 · 可去重'];
  if(q.reasons.unsafe.lines.includes(line))return ['gap','文字未过检查'];
  return ['fix','类型不符'];
}
function chooseLane(id,edit=false){
  branch=nodeId=id;editNode=edit?id:'';app.scope='all';rememberCursor(true);results();
  if(edit){if(app.mode!=='kt')providers();else $('ask').focus()}
}
function compareLane(id){
  const q=checkLane(plan,id),[status,reason]=verdict(q,sampleLine),out=el('section','','proofLane');
  const selected=branch===id,code=laneCode(plan,id),head=el('div','','bar');
  out.dataset.sink=id;out.classList.toggle('selected',selected);
  const toggle=button(laneName(plan,id),()=>chooseLane(id),'laneChoice');toggle.setAttribute('aria-pressed',selected);
  const count=button(`${q.direct?'有输出':'符合'} ${q.usable}/${q.total}`,()=>{
    branch=nodeId=id;editNode='';app.scope=q.usable===q.total?'all':'issues';rememberCursor(true);results()
  },'laneCount');count.title=q.direct?'查看这一路没有输出的样片':'定位该出口不符合格式的样片';
  head.append(toggle,count);out.append(head);
  for(const step of pathFor(id).map(k=>nodes().get(k))){
    if(['match','exact'].includes(step.type))out.append(el('small',`${names[step.type]}：${caption(step)}`))
  }
  const row=plan.results[id].find(r=>r.line===sampleLine),raw=row.annotations.map(a=>a.text).join(' · ');
  const proof=el('div','','proofText');
  if(q.direct){
    const mixed=new Set(row.annotations.map(a=>a.kind)).size>1;
    if(row.annotations.length)proof.append(el('span',row.annotations.map(a=>(mixed?types[a.kind]+'：':'')+JSON.stringify(a.text)).join(', ')))
  }else if(status==='ok'||q.repairable.lines.includes(sampleLine))proof.append(el('span',q.preview[sampleLine]));
  else if(raw)proof.append(el('span',raw));
  if(proof.textContent.length>120){
    const more=button('展开全文',()=>{more.textContent=proof.classList.toggle('expanded')?'收起':'展开全文'},'expandText');
    proof.classList.add('longText');proof.append(more)
  }
  const info=el('div','','bar'),why=el('small',reason,status);
  if(!q.direct&&!raw)why.textContent+=' · '+(app.rows[indexOf(sampleLine)].items.length?'未得到所需字段':'无原标注');
  if(!q.direct&&q.repairable.lines.includes(sampleLine))why.textContent='原输出重复 · 打包时去重';
  info.append(why,button(threadNav?`仅改 ${code} 路`:`追改 ${code}`,()=>chooseLane(id,true),'amend','agent'));
  out.append(proof,info);
  if(selected){
    const rawView=el('details','','rawView');rawView.append(el('summary','查看出口原文与核验标准'),el('p',raw||'无输出'));
    if(q.direct){
      rawView.firstChild.textContent='查看出口原文与工作包说明';
      rawView.append(el('small','仅工作包可按标签或整图文案清洗。直接下载 JSONL 保留原文、顺序和重复项。'));
      out.append(rawView);return out
    }
    const standards=el('div','','row');
    for(const [key,label] of [['tags','物品标签'],['caption','整图描述']]){
      const c=plan.quality[id][key];standards.append(button(`${label} ${c.usable}/${c.total}`,()=>{
        if(!formats.has(plan))formats.set(plan,new Map());formats.get(plan).set(id,key);app.scope='all';results()
      },key===formatOf(plan,id)?'active':''))
    }
    rawView.append(standards,el('small','仅切换文字核验标准，不改变输出。工作包按所选格式清洗，不自动过滤类型。'));out.append(rawView)
  }
  return out
}
function proofDesk(){
  const rows=diffRows(),q=checkLane(plan,branch),issues=rows.filter(r=>!q.lines.includes(r.line));
  if(q.direct&&!issues.length)app.scope='all';
  const shown=app.scope==='issues'&&issues.length?issues:rows;
  if(!shown.some(r=>r.line===sampleLine))sampleLine=shown[0].line;
  rememberCursor();
  const box=$('results'),side=$('inspector'),stage=$('lightbox');
  $('heading').textContent='样片';$('branches').replaceChildren(el('small',q.direct?branchName(branch):`${laneCode(plan,branch)} 路`));
  const filter=button(`${q.direct?'无输出':'不符'} ${issues.length}`,()=>{app.scope='issues';results()},app.scope==='issues'?'active':'');filter.disabled=!issues.length;
  $('scope').replaceChildren(button('全部 '+rows.length,()=>{app.scope='all';results()},app.scope==='all'?'active':''),filter);
  box.replaceChildren();
  for(const r of shown){
    const [status,text]=verdict(q,r.line),name=titleOf(app.rows[r.i]);
    const shot=button('',()=>{sampleLine=r.line;results()},'shot'+(sampleLine===r.line?' current':''));
    shot.dataset.line=r.line;shot.title=name+' · '+text;shot.setAttribute('aria-pressed',sampleLine===r.line);
    const caption=el('div');caption.append(el('span',name),el('small',text,status));shot.append(image(r.i),caption);box.append(shot)
  }
  box.querySelector('.current').scrollIntoView({block:'nearest',inline:'nearest'});
  const i=indexOf(sampleLine),row=app.rows[i],hero=el('div','','proofImage'),meta=el('div','','bar');
  const view=annotatedPhoto(i,'proof');hero.append(view.frame);
  hero.onclick=e=>{if(e.target===hero)showPhoto(i)};
  meta.append(button(titleOf(row),()=>showPhoto(i),'','expand'));
  if(view.controls.childElementCount)meta.append(view.controls);
  else meta.append(el('small',row.media?`${row.media.width} × ${row.media.height}   /   ${row.media.format}`:app.asset.example?'内置示例':'文字素材'));
  stage.replaceChildren(hero,meta);
  const top=el('div','','bar proofHead');top.append(el('h2','图文校对'),el('small','已试算 · '+rows.length+' 项','ok'));
  const source=el('div','','sourceProof'),kinds=[...new Set(row.items.map(a=>a.kind))];
  source.append(button('原标注',()=>showPhoto(i),'sourceLink','eye'));
  if(!row.items.length)source.append(button('暂无标注 · 查看素材',()=>showPhoto(i),'gap'));
  for(const kind of kinds){
    const line=el('div','','sourceLine');line.append(el('small',types[kind]||kind));
    const fields=el('div'),left=plan.sinks.flatMap(s=>plan.results[s.id].find(r=>r.line===sampleLine).annotations.map(a=>a.text));
    for(const item of row.items.filter(a=>a.kind===kind)){
      const part=el(left.includes(item.text)?'span':'del',item.text);
      if(view.count){
        const link=el('button','','sourceItem');link.append(part);fields.append(link);
        view.bind(link,view.entries.find(e=>e.kind===item.kind&&e.vertex===item.vertex))
      }else fields.append(part)
    }
    line.append(fields);source.append(line)
  }
  view.restore();side.replaceChildren(top,source,...plan.sinks.map(s=>compareLane(s.id)));
  const summary=el('div','','qualitySummary');
  if(q.direct){
    summary.append(el('b',`${branchName(branch)} · 有输出 ${q.usable}/${q.total}`));
    for(const [reason,n] of q.empty)summary.append(el('span',`${reason} ${n}`));
    side.append(summary)
  }else{
    summary.append(el('b',`${laneCode(plan,branch)} 路 · 格式符合 ${q.usable}/${q.total}`));
    if(q.repairable.count)summary.append(el('span',`文本去重后可用 ${(q.usable+q.repairable.count)}/${q.total}`,'fix'));
    if(q.reasons.missing.count)summary.append(el('span',`缺件 ${q.reasons.missing.count}`,'gap'));
    side.append(summary,el('small','只检查文字格式，内容是否合意请看样片。','formatHint'))
  }
  delivery(rows,rows.filter(r=>r.change));
  const next=$('next'),pack=next.querySelector('.handoff');pack.replaceChildren(icon('album'),document.createTextNode(`${laneCode(plan,branch)} 路工作包…`));
  if(q.direct)next.prepend(el('b',`直接下载 JSONL · ${branchName(branch)}`,'downloadLane'));
  else next.prepend(pack);
  if(undoStack.length)next.append(button('回到上一版',undo,'undoProof','undo'));
  dock();
  side.querySelector('.proofLane.selected').scrollIntoView({block:'nearest'})
}
function results(){
  const proof=!!plan.quality;
  $('review').classList.toggle('directProof',directProof());
  $('review').classList.toggle('proofDesk',proof);$('lightbox').hidden=!proof;
  if(proof)return proofDesk();
  rememberCursor();
  const rows=diffRows(),changes=rows.filter(r=>r.change),box=$('results'),side=$('inspector'),next=$('next');
  $('heading').textContent=`${branchName(branch)} · ${rows.length} 项`;
  $('branches').replaceChildren(...plan.sinks.map(s=>button(branchName(s.id),()=>{branch=s.id;nodeId=s.id;editNode='';rememberCursor(true);results()},s.id===branch?'active':'')));
  $('scope').replaceChildren(...[['all',`全部 ${rows.length}`],['changed',`有改动 ${changes.length}`],['empty',`待补 ${rows.filter(r=>r.needs_review).length}`]].map(([k,t])=>button(t,()=>{app.scope=k;results()},app.scope===k?'active':'')));
  $('branches').querySelector('.active').scrollIntoView({block:'nearest',inline:'nearest'});
  box.replaceChildren();for(const r of rows){
    if((app.scope==='changed'&&!r.change)||(app.scope==='empty'&&!r.needs_review))continue;
    const card=el('article'),b=button('',()=>showPhoto(r.i),'mini');b.append(image(r.i));b.title=titleOf(app.rows[r.i]);const text=el('div');text.append(el('b',b.title));
    const tags=el('div','','tags');for(const v of r.lost)tags.append(el('del',v,'removed'));for(const v of r.after)tags.append(el('span',v,r.added.includes(v)?'added':''));if(!r.after.length)tags.append(el('small','无匹配内容'));text.append(tags);
    const refs=r.annotations.filter(a=>a.links.length||objectBox(a));if(refs.length){const more=el('details');more.append(el('summary','区域与关系'));for(const a of refs){if(objectBox(a))more.append(el('small',a.text+' · '+a.bbox.map(n=>Math.round(n*100)+'%').join(' / ')));for(const e of a.links)more.append(el('small',e.text+' → '+e.target))}text.append(more)}
    card.append(b,text);box.append(card)
  }
  if(!box.childElementCount)box.append(el('p','没有符合条件的项。'));
  const base=branch===plan.sinks[0].id?'原标注':branchName(plan.sinks[0].id);
  side.replaceChildren(el('small','输出','label'),el('h2',branchName(branch)),el('p',`相比${base}，${changes.length} 项有变化。`),filmstrip(rows.map(r=>r.i),showPhoto));
  delivery(rows,changes);dock()
}
function delivery(rows,changes){
  const next=$('next');next.replaceChildren();if(demo()||plan.approved){
    next.append(button(`下载 ${rows.length} 项标注`,()=>download(false),'full primary','download'));
    if(changes.length&&changes.length<rows.length)next.append(button(`仅下载改动的 ${changes.length} 项`,()=>download(true),'full changedOnly'));
    if(!demo()&&!window.site)next.append(button(plan.shared.includes(branch)?'撤回共享':'共享给 MCP',share,'full outline','share'))
  }else if(window.site?.pilot){
    next.append(button('确认并下载 · 免费',approve,'full primary','download'))
  }else{
    const b=button(plan.charge?`确认并下载 · ${plan.charge} 图额度`:'确认并下载 · 免扣',approve,'full primary','download');b.disabled=plan.charge>app.state.remaining;next.append(b,el('small',`余 ${app.state.remaining} 图。确认不等于分享。`))
  }
  next.append(button('工作包…',handoff,'full outline handoff','album'),el('small','直接下载仅含标注。工作包可附预览图。'))
}
function downloadName(changed){
  const name=directProof()?app.asset.name.replace(/[^\p{L}\p{N} _-]+/gu,'_').slice(0,48):app.asset.name;
  return name+'-'+branchName(branch)+(changed?'-变化':'')+'.jsonl'
}
async function download(changed){
  let blob=demo()?new Blob([plan.results[branch].map(r=>JSON.stringify({key:r.key,annotations:r.annotations.map(({kind,text})=>({kind,text}))})).join('\n')+'\n'],{type:'application/x-ndjson'}):await api(`/download/${plan.pipeline}/${branch}`,null,'GET',true);
  if(changed){const rows=diffRows(),lines=(await blob.text()).trimEnd().split('\n');if(lines.length!==rows.length)throw Error('输出已变化，请重新确认。');blob=new Blob([lines.filter((l,i)=>rows[i].change).join('\n')+'\n'],{type:'application/x-ndjson'})}
  const a=el('a');a.href=URL.createObjectURL(blob);a.download=downloadName(changed);a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000)
}
async function confirmPlan(){await api('/pipeline/'+plan.pipeline+'/approve',null,'POST');Object.assign(plan,await api('/pipeline/'+plan.pipeline));await sync();results()}
async function approve(){await confirmPlan();await download(false)}
function share(){const id=branch,p=plan,open=p.shared.includes(id);const change=async()=>{await api(`/release/${p.pipeline}/${id}`,null,open?'DELETE':'POST');Object.assign(plan,await api('/pipeline/'+p.pipeline));closeDialog();results();toast(open?'已停止后续领取。':'当前输出已共享。')};if(open)return change();confirmBox('分享'+branchName(id)+'？','持有本工作区 MCP 凭证的客户端可以领取此分支的最终文本和行号，已领取的内容无法收回。','确认分享',change)}

// One composer, bound to a snapshot of the media selection or a specific graph revision.
function anchor(){
  if(app.tab==='chat')return chat.context;
  if(app.tab==='library'){
    const indices=scopeItems(),lines=indices.map(i=>app.rows[i].line);
    const a={lines,indices,label:(app.picked.size?'已选':lines.length===app.rows.length?'全部':'筛选')+' '+lines.length+' 项'};
    if(!threadNav)return a;
    const cur=views.get(scopeKey(lines)),base=cur&&!cur.plan.scratch?cur.plan:null;
    return {...a,base,sink:base?cur.branch:''}
  }
  const lines=planLines(plan),indices=lines.map(indexOf);
  if(plan.scratch)return {indices,lines,base:null,sink:'',label:`待规划 · ${lines.length} 项`};
  const id=app.tab==='result'?branch:nodeId,n=nodes().get(id);
  const count=plan.paths.filter(p=>p.nodes.includes(id)).length;
  if(threadNav){
    const a={lines,indices,base:plan,sink:branch};
    if(editNode!==id)return {...a,label:`整图 · ${lines.length} 项`};
    const label=count>1?`共用 ${count} 路 · ${nodeTitle(n)}`:`仅 ${laneCode(plan,branch)} 路 · ${nodeTitle(n)}`;
    return {...a,node:id,step:n,label}
  }
  if(app.tab==='result'&&plan.quality)return {lines,indices:lines.map(indexOf),node:id,label:`仅追改 ${laneCode(plan,id)} 路`,step:n};
  const scope=n.type==='select'?lines.length+' 项':count>1?`共用 ${count} 路`:'仅本支';
  return {lines,indices:lines.map(indexOf),node:n.type==='select'?undefined:id,label:nodeTitle(n)+' · '+scope,step:n};
}
function cancelStepEdit(){
  editNode='';
  if(app.tab==='chat'){
    const a=chat.context;
    return enterChat({...a,node:null,step:null,label:`整图 · ${a.lines.length} 项`})
  }
  dock()
}
function dock(){
  const a=anchor(),t=$('target');t.replaceChildren();
  const viewed=!a.node&&viewedOutput(a.base);
  const versions=threadNav&&a.base?.pipeline?selectedChat.get(threadScope(a.lines))?.turns.filter(t=>t.pipeline)||[]:[];
  const version=versions.findIndex(t=>t.pipeline===a.base.pipeline);
  const old=version>=0&&version<versions.length-1?`V${version+1} · `:'';
  const label=old+(viewed?`整图 · 正在看第 ${viewed} 路`:a.label);
  if(a.step||viewed)t.append(icon('flow'));else if(app.picked.size||app.tab==='chat')for(const i of a.indices.slice(0,3))t.append(image(i));else t.append(icon('album'));
  t.title=`${label} · 发送时固定 ${a.lines.length} 项`;t.append(el('b','@ '+label));
  if(threadNav&&a.node)t.append(tool('close','取消追改，改为整图',cancelStepEdit,'cancelStep'));
  if(app.tab==='library'&&app.picked.size)t.append(tool('close','取消选择',()=>{resetSelection();selectionUI()}));
  paintComposer(a);flowRibbon();$('disclosure').classList.toggle('paid',app.mode==='kt');
}
function reply(text,extra){const r=$('reply');r.replaceChildren(el('span',text));if(extra)r.append(extra);r.hidden=!text}
function conversation(){enterChat()}
function providers(){
  if(window.site)return demo()&&app.state.kt_enabled?setProvider('kt'):site.settings('model');
  const d=modal('连接助手');
  const allowed=app.token?app.state.kt_enabled:app.ktAvailable;
  const b=choice('KT Agent',allowed?'使用站点配置的模型，可能产生费用。':'启动时未配置 KT 模型。','flow',()=>setProvider('kt'));
  b.dataset.mode='kt';b.disabled=!allowed;d.append(b);
  if(demo())d.append(choice('浏览离线示例','点选示例对话，按现有记录预览。不会调用模型。','photo',()=>setProvider('guide')));
  d.append(el('p','发送内容包括当前需求、同一上下文最近六轮对话、统计、分支操作类型或所选步骤参数。不附带原图或整批标注。'));
  d.append(choice('外部 Agent 用 MCP','由客户端主动调用，只需一次授权。','agent',grants))
}
async function setProvider(mode){
  if(mode!=='guide'){
    if(!app.token)return login(()=>setProvider(mode),true);
    if(mode==='kt'&&!app.state.kt_enabled){providers();return}
    if(demo())return confirmBox('在私人工作区继续？','复制这组示例标注和当前流程供 Agent 使用。不会自动发送需求。','复制并连接',async()=>{
      const d=await api('/examples/copy',null,'POST');await sync();const a=app.state.assets.find(x=>x.id===d.asset);
      const current=app.tab,old=current==='chat'?chat.context.base:plan,id=current==='chat'?chat.context.node:nodeId,sink=current==='chat'?chat.context.sink:branch;
      let privatePlan=null;
      if(old){const saved=await api('/pipeline',{asset:a.id,graph:old.graph});privatePlan=await api('/pipeline/'+saved.pipeline)}
      app.keepInput=true;app.asset=a;undoStack.length=0;app.history=[];app.turns=[];plan=null;app.mode=mode;closeDialog();
      if(privatePlan)activate(privatePlan,sink,id,false);
      nav();
      if(current==='chat'){
        const ctx={...chat.context,base:privatePlan};clearBrief();enterChat(ctx);
      }else if(old&&current!=='library'){present(privatePlan,sink,id,false);if(current==='result')show('result')}else show('library');dock();$('ask').focus()
    })
  }
  if(app.mode!==mode){app.mode=mode;const ctx=chat.context;clearBrief();if(app.tab==='chat')enterChat(ctx)}closeDialog();dock();$('ask').focus()
}
function login(after,stay=false){const d=modal('进入工作区');d.append($('loginTemplate').content.cloneNode(true));$('gate').onsubmit=e=>{e.preventDefault();task(async()=>{app.token=$('key').value.trim();$('key').value='';try{await sync()}catch(err){app.token='';throw err}closeDialog();if(!stay&&app.state.assets.length)await loadAsset(app.state.assets[0]);else nav();if(after)await after();else if(!app.state.assets.length)collections()})}}
function collections(){const d=modal('素材集');for(const a of [guest,...(app.state?.assets||[])])d.append(choice(a.name,a===guest?'内置示例':a.generated?'复看本机 GBC 标注':a.images+' 项','album',()=>openCollection(a)));d.append(button('添加图片与标注',batchImages,'outline full','photo'),button('只导入标注',importDialog,'full','upload'),button('短视频用段清单',cutSheet,'full','list'))}
function account(){if(!app.token)return login();modal('我的工作区').append(el('p',`可用 ${app.state.remaining} 图额度 · ${app.state.assets.length} / 5 个素材集`),choice('素材集','切换当前素材集','album',collections),choice('外部 Agent','管理可直接运行的素材集','agent',grants),choice('退出','清空页面会话，凭证仍有效','user',()=>location.reload()))}
function importDialog(){
  if(!app.token)return login(importDialog);
  const d=modal('导入已有标注');d.append($('uploadTemplate').content.cloneNode(true));decorate(d);let content='';const drop=$('drop');
  async function file(f){content='';$('raw').value='';$('fileTitle').textContent='选择文件';if(!f)return;if(f.size>400000||!(/\.(txt|jsonl)$/i.test(f.name)))throw Error('请选择小于 400 KB 的 TXT 或 JSONL。');content=await f.text();$('name').value=f.name.replace(/\.[^.]+$/,'').slice(0,60);$('fileTitle').textContent=f.name}
  drop.ondragover=e=>{e.preventDefault();drop.classList.add('over')};drop.ondragleave=()=>drop.classList.remove('over');drop.ondrop=e=>{e.preventDefault();drop.classList.remove('over');task(()=>file(e.dataTransfer.files[0]))};$('file').onchange=e=>task(()=>file(e.target.files[0]));$('raw').oninput=()=>{content='';$('file').value='';$('fileTitle').textContent='选择标注文件，或继续输入文字'};
  $('importForm').onsubmit=e=>{e.preventDefault();task(async()=>{let v=(content||$('raw').value).trim();if(!v)throw Error('请先选文件或粘贴一行描述。');if(!v.startsWith('{'))v=v.split(/\r?\n/).filter(s=>s.trim()).map(caption=>JSON.stringify({caption})).join('\n');const a=await api('/asset',{name:$('name').value.trim()||'新素材集',jsonl:v});await sync();await loadAsset(app.state.assets.find(x=>x.id===a.asset),'upload');closeDialog();toast(`${a.dedup?'打开已有素材集':'已导入'} · ${a.images} 项`)})}
}
async function historyDialog(){if(!demo())await sync();const d=modal('整理记录'),all=demo()?app.history:app.state.pipelines.filter(p=>p.asset===app.asset.id);if(!all.length)d.append(el('p','尚未整理，点击素材后在底部输入要求。'));
  const current=anchor();
  all.forEach((p,i)=>{
    const lines=demo()?planLines(p):p.lines||app.rows.map(r=>r.line);
    const changed=scopeKey(lines)!==scopeKey(current.lines);
    const hint=demo()?p.stats.images+' 项':p.approved?'已确认':'未确认';
    const info=threadNav?`${lines.length} 项 · ${changed?'其他选区':'当前选区'} · ${hint}`:hint;
    const b=choice(`${modes[p.role]}　/　${all.length-i}`,info,'history',async()=>{
      const data=demo()?p:await api('/pipeline/'+p.id);
      closeDialog();present(data);
      if(threadNav&&changed)toast('正在查看其他选区的 Graph，图库选择未变。')
    });
    b.dataset.pipeline=p.id||'';d.append(b)
  })
}
function undo(){
  const old=undoStack.pop();if(!old)return;
  activate(old.plan,old.branch,old.nodeId,false);sampleLine=old.sampleLine;app.scope=old.scope||'all';rememberCursor(old.viewed);
  show('graph');reply('已回到上一版。')
}
function wide(){if(app.tab!=='library'){$('stage').classList.toggle('wide');draw(true)}}
if(!document.documentElement.classList.contains('site')){
  wire('home',collections);wire('account',account);wire('graphTab',openGraph);wire('libraryTab',()=>libraryView())
}
wire('album',collections);wire('add',importDialog);wire('import',importDialog);
wire('versions',historyDialog);wire('provider',providers);wire('agent',conversation);wire('undo',undo);wire('expand',wide);
wire('return',()=>libraryView());wire('resultTab',()=>show(app.tab==='result'?'graph':'result'));
wire('pick',()=>{if(app.picking){app.multi=false;return enterChat()}app.multi=!app.multi;selectionUI()});wire('all',()=>{if(app.picked.size)resetSelection();else app.picked=new Set(visible());selectionUI()});
wire('remove',()=>confirmBox('移除素材集？','只移除未被方案引用的本地标注。','移除',async()=>{await api('/asset/'+app.asset.id,null,'DELETE');await sync();await loadAsset(guest);closeDialog()}));
wire('help',()=>{const d=modal('工作台快捷键');for(const [k,v] of [['Ctrl / Shift + 单击','多选 / 连选'],['空格','放大预览'],['/','搜索'],['Enter','发送需求'],['F','切换全幅流程'],['Esc','取消选择']]){const b=el('div','','bar');b.append(el('kbd',k),el('p',v));d.append(b)}});
$('q').oninput=()=>search($('q').value,app.filter);$('showAll').onclick=()=>search();$('listView').onclick=()=>$('grid').classList.toggle('list');
$('zoom').oninput=()=>{$('grid').style.setProperty('--columns',8-Number($('zoom').value));$('grid').classList.remove('list')};

$('plus').onclick=()=>{scale=Math.min(1.8,scale+.15);draw()};$('minus').onclick=()=>{scale=Math.max(.4,scale-.15);draw()};$('fit').onclick=()=>draw(true);window.addEventListener('resize',()=>draw(true));
const vp=$('viewport');let drag;
vp.onpointerdown=e=>{if(e.target.closest('button,path')||e.pointerType==='touch')return;drag=[e.clientX+vp.scrollLeft,e.clientY+vp.scrollTop];vp.setPointerCapture(e.pointerId)};
vp.onpointermove=e=>{if(drag){vp.scrollLeft=drag[0]-e.clientX;vp.scrollTop=drag[1]-e.clientY}};vp.onlostpointercapture=()=>drag=null;
$('ask').onfocus=()=>{$('transcript').hidden=true};
$('prompt').onsubmit=e=>{e.preventDefault();task(send)};
$('ask').onkeydown=e=>{if(e.isComposing)return;if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();task(send)}};
document.addEventListener('keydown',e=>{
  if((window.site&&$('stage').hidden)||busy||$('modal').open||e.altKey||e.metaKey||e.ctrlKey||e.isComposing||['INPUT','TEXTAREA'].includes(e.target.tagName))return;
  if(e.key==='Escape'){$('transcript').hidden=true;if(app.tab==='library'){resetSelection();selectionUI()}else if($('stage').classList.contains('wide'))wide()}
  if(e.key==='f')wide();if(app.tab!=='library')return;
  if(e.key==='/'){e.preventDefault();$('q').focus()}
  if(e.code==='Space'&&(!e.target.closest('button')||e.target.closest('.asset'))&&visible().length){e.preventDefault();showPhoto(app.key)}
  if(e.key==='ArrowRight'||e.key==='ArrowLeft'){const list=visible(),i=list.indexOf(app.key),next=list[i+(e.key==='ArrowRight'?1:-1)];if(next!=null){e.preventDefault();choose(next,e);$('grid').querySelector(`[data-i="${next}"]`).focus()}}
});
