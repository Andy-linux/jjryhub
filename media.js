'use strict';
// The cursor belongs to the active plan, not to a tab. Retain a cursor per immutable selection.
const views=new Map(),objects=new Map();
function visualKey(i){return `${app.asset.id}/${app.rows[i].line}`}
function objectFocus(i){return objects.get(visualKey(i))}
// Source annotations only. A pipeline may rename or remove a vertex in its output.
function objectBox({kind,bbox:b}){
  return kind==='entity'&&Array.isArray(b)&&b.length===4&&b.every(n=>Number.isFinite(n)&&n>=0&&n<=1)&&
    b[0]<b[2]&&b[1]<b[3]&&(b[0]>0||b[1]>0||b[2]<1||b[3]<1)
}
function observations(items){
  const groups=new Map(),names=new Map(),related=new Map();
  for(const item of items){
    const key=item.kind+'|'+item.vertex;
    if(!groups.has(key))groups.set(key,{...item,bbox:null,texts:[],edges:new Map()});
    const e=groups.get(key);e.texts.push(item.text);
    if(objectBox(item))e.bbox=item.bbox;
    for(const link of item.links){
      e.edges.set(JSON.stringify([link.target,link.text]),link);
      const phrase=link.text.trim(),map=item.kind==='image'||item.kind==='entity'?names:related;
      if(phrase&&phrase.length<(map.get(link.target)?.length??Infinity))map.set(link.target,phrase)
    }
  }
  return [...groups.values()].map(({edges,...e})=>{
    const short=e.texts.find(t=>t.length<=24&&!/[。！？.!?]/.test(t));
    const name=e.kind==='entity'&&(names.get(e.vertex)||short||related.get(e.vertex));
    return {...e,links:[...edges.values()],name:name||e.texts[0]}
  })
}
function annotatedPhoto(i,mode){
  const row=app.rows[i],entries=observations(row.items),pic=image(i),frame=el('span','','frame'),controls=el('div','','regionTools');
  const graph=mode==='graph',hasImage=!!(row.preview||app.asset.example),marks=new Map(),labels=new Map();
  let selected=entries.find(e=>e.vertex===objectFocus(i)?.vertex&&e.kind===objectFocus(i)?.kind),isolated=false,original=false;
  const fit=(w,h)=>frame.style.setProperty('--ratio',w/h);
  if(row.media)fit(row.media.width,row.media.height);
  const img=pic.querySelector('img');
  if(img){
    img.onload=()=>fit(img.naturalWidth,img.naturalHeight);
    img.addEventListener('error',()=>{for(const mark of marks.values())mark.remove();marks.clear();controls.replaceChildren()})
  }
  if(mode==='proof'){
    const open=tool('expand','查看图片、来源与原始标注',()=>showPhoto(i),'openPhoto');open.replaceChildren(pic);frame.append(open)
  }else frame.append(pic);
  const toggle=button('原图',()=>{original=!original;paint(selected)},'toggleRegions');
  const only=button('只看所选',()=>{isolated=!isolated;original=false;paint(selected)},'onlyRegion');
  function paint(active){
    const targets=new Set(active?[active.vertex,...active.links.map(l=>l.target)]:[]);
    const focusOne=isolated&&active?.bbox;
    const visible=[...marks.keys()].some(e=>targets.has(e.vertex));
    for(const [e,mark] of marks){
      const hot=targets.has(e.vertex);
      mark.hidden=original||(isolated&&visible&&(focusOne?e!==active:!hot));
      mark.classList.toggle('highlight',hot);
      mark.firstChild.hidden=marks.size>5&&(!hot||(active?.bbox?e!==active:targets.size>5));
      if(!graph)mark.setAttribute('aria-pressed',String(e===selected))
    }
    for(const [e,nodes] of labels)for(const node of nodes){
      node.classList.toggle('focus',active===e);
      node.classList.toggle('linked',!!active&&active!==e&&(targets.has(e.vertex)||e.links.some(l=>l.target===active.vertex)));
      node.setAttribute('aria-pressed',String(e===selected))
    }
    toggle.textContent=original?'显示标注':'原图';toggle.setAttribute('aria-pressed',String(original));
    only.textContent=isolated?'全部区域':'只看所选';only.disabled=!visible&&!isolated;only.setAttribute('aria-pressed',String(isolated))
  }
  function bind(node,e,box=false){
    if(!box){if(!labels.has(e))labels.set(e,[]);labels.get(e).push(node)}
    // A newly opened dialog can appear under a stationary pointer.
    node.onpointermove=ev=>{if(ev.pointerType==='mouse'&&!isolated&&(ev.movementX||ev.movementY)&&!node.matches('.focus,.highlight'))paint(e)};
    node.onpointerleave=node.onblur=()=>paint(selected);
    node.onfocus=()=>{if(!isolated)paint(e)};
    node.onclick=()=>{
      selected=e;objects.set(visualKey(i),e);original=false;paint(e);
      if(box)labels.get(e)?.[0].scrollIntoView({block:'nearest'});
      else if(marks.size)frame.scrollIntoView({block:'nearest'})
    }
  }
  if(hasImage)for(const e of entries){
    if(!e.bbox)continue; // observations() has one entity per vertex.
    const [l,t,r,b]=e.bbox,mark=el(graph?'span':'button','','region');
    mark.style.cssText=`left:${l*100}%;top:${t*100}%;width:${(r-l)*100}%;height:${(b-t)*100}%`;
    const tag=el('span',e.name);if(l>.5)tag.classList.add('alignRight');if(t>.7)tag.classList.add('alignBottom');
    mark.title=e.name;mark.setAttribute('aria-label',e.name);mark.append(tag);
    if(!graph)bind(mark,e,true);
    marks.set(e,mark);frame.append(mark)
  }
  if(marks.size){
    frame.classList.add('anchored');
    if(marks.size>5){
      frame.classList.add('dense');
      // Initial view only: follow the image's named edges, skipping near-full backgrounds.
      for(const edge of entries.find(e=>e.kind==='image')?.links||[]){
        if(selected)break;
        const item=entries.find(e=>e.vertex===edge.target&&marks.has(e));
        if(!item||!edge.text.trim())continue;
        const [l,t,r,b]=item.bbox;
        if((r-l)*(b-t)<.9)selected=item
      }
      selected??=marks.keys().next().value
    }
    if(marks.size>1)controls.append(only);controls.append(toggle)
  }else if(hasImage&&entries.length)controls.append(el('small','有描述，暂无可定位的对象框'));
  paint(selected);
  return {entries,frame,controls,bind,hasImage,count:marks.size,restore:()=>paint(selected)}
}
function reviewObject(i){
  closeDialog();const line=app.rows[i].line;
  // Inspecting an item outside the current selection does not select it in the library.
  const outside=!anchor().lines.includes(line);
  return restoreGraph(outside?[line]:null).then(()=>{if(app.tab==='graph'&&planLines(plan).includes(line)){sampleLine=line;focusStep(nodeId)}})
}
function scopeKey(lines){return app.asset.id+':'+lines.slice().sort((a,b)=>a-b).join(',')}
function planLines(p){return p.results[p.sinks[0].id].map(row=>row.line)}
// A scope points at its current version. Looking at an older version must not
// destroy the viewed branch, node or sample of the newer one.
const versionCursors=new Map();
function versionKey(p){return p.pipeline||p}
function viewedOutput(p){
  if(!threadNav||!p?.pipeline)return;
  const cur=versionCursors.get(p.pipeline);
  if(!cur?.viewed)return;
  return p.sinks.findIndex(s=>s.id===cur.branch)+1||undefined
}
function rememberCursor(viewed){
  if(!plan)return;
  const previous=versionCursors.get(versionKey(plan));
  const cursor={branch,nodeId,sampleLine,scope:app.scope,
    viewed:viewed??(previous?.branch===branch&&previous.viewed)};
  versionCursors.set(versionKey(plan),cursor);
  views.set(scopeKey(planLines(plan)),{plan,...cursor,undo:undoStack.slice()})
}
function activeDraft(){
  if(app.tab==='chat'){
    const a=chat.context;
    if(!a)return null;
    const saved=views.get(scopeKey(a.lines));
    if(!threadNav)return saved||null;
    if(!a.base)return null;
    if(saved&&versionKey(saved.plan)===versionKey(a.base))return saved;
    const p=a.base,cursor=versionCursors.get(versionKey(p));
    const sink=p.paths.find(x=>x.sink===a.sink)||p.paths.at(-1);
    return {plan:p,branch:sink.sink,nodeId:sink.nodes.at(-2),...cursor}
  }
  return app.tab==='library'?views.get(scopeKey(scopeItems().map(i=>app.rows[i].line)))||null:plan?{plan,branch,nodeId}:null
}
function activate(p,sink='',focus='',remember=true){
  const key=scopeKey(planLines(p)),prior=views.get(key),cursor=versionCursors.get(versionKey(p));
  if(!prior||!plan||scopeKey(planLines(plan))!==key)undoStack.splice(0,undoStack.length,...(prior?.undo||[]));
  if(remember&&prior&&!prior.plan.scratch&&versionKey(prior.plan)!==versionKey(p)){
    const {plan,branch,nodeId,sampleLine,scope,viewed}=prior;
    undoStack.push({plan,branch,nodeId,sampleLine,scope,viewed});if(undoStack.length>15)undoStack.shift()
  }
  plan=p;editNode='';
  const preferred=sink||cursor?.branch||prior?.branch;
  branch=p.sinks.some(s=>s.id===preferred)?preferred:p.sinks.at(-1).id;
  const target=focus||cursor?.nodeId;
  nodeId=pathFor(branch).includes(target)?target:pathFor(branch).at(-2);
  sampleLine=cursor?.sampleLine??prior?.sampleLine??null;
  app.scope=cursor?.branch===branch?cursor.scope:'all';
  if(demo()&&!app.history.includes(p)){app.history.unshift(p);app.history.length=Math.min(15,app.history.length)}
  rememberCursor();
}
function returnToScope(a){
  if(!a)return;
  const same=scopeKey(a.lines)===scopeKey(scopeItems().map(i=>app.rows[i].line));
  if(!same){app.filter='all';$('q').value='';app.picked=new Set(a.lines.map(indexOf).filter(i=>i>=0));app.key=[...app.picked][0]??0;app.multi=false}
}
function libraryView(){
  if(app.tab==='graph'||app.tab==='result'){
    rememberCursor();
    if(!threadNav){
      returnToScope({lines:planLines(plan)});
      if(sampleLine&&app.picked.has(indexOf(sampleLine)))app.key=indexOf(sampleLine)
    }
  }else if(!threadNav&&app.tab==='chat')returnToScope(chat.context);
  show('library')
}
// Trials open their own result cursor. Restore the original selection, draft and
// composer together; never keep blob URLs or credentials in a second store.
let beforeTrial=null;
const trialNames=new Map();
function saveSelection(){
  const {asset,key,multi,filter,mode,turns,history,scope,tab,picking}=app;
  return {asset,tab,query:$('q').value,text:$('ask').value,scroll:$('surface').scrollTop,
    fields:{key,multi,filter,mode,turns,history,scope,picking,picked:new Set(app.picked)},
    brief:{...chat},views:new Map(views),objects:new Map(objects),cursors:new Map(versionCursors),undo:undoStack.slice(),plan,branch,nodeId,sampleLine,editNode};
}
async function exitTrial(){
  const prior=beforeTrial;if(!prior)return;
  await loadAsset(prior.asset);
  Object.assign(app,prior.fields);Object.assign(chat,prior.brief);
  for(const [map,copy] of [[views,prior.views],[objects,prior.objects],[versionCursors,prior.cursors]]){
    map.clear();for(const [k,v] of copy)map.set(k,v)
  }
  undoStack.splice(0,undoStack.length,...prior.undo);
  ({plan,branch,nodeId,sampleLine,editNode}=prior);$('q').value=prior.query;
  beforeTrial=null;$('exitTrial').hidden=true;
  if(prior.tab==='chat')enterChat(chat.context);else show(prior.tab);
  $('ask').value=prior.text;$('surface').scrollTop=prior.scroll;
}
wire('exitTrial',exitTrial);
wire('tryInk',()=>tryBatch('ink'));wire('tryPhoto',()=>tryBatch('photo'));
async function tryBatch(kind){
  if(!app.token)return login(()=>tryBatch(kind),true);
  if(app.state.pipelines.length&&!('reusable' in app.state.pipelines[0]))throw Error('试批需要新版服务，请重启新版工作台。');
  const saved=beforeTrial||saveSelection(),hint=$('tryHint'),message=hint.textContent;
  hint.textContent='正在本机试算两路文字…';
  try{
    let run;
    if(kind==='ink')run=await api('/flow/sample',{});
    else{
      const {asset}=await api('/examples/copy',null,'POST');
      const graph={nodes:[{id:'input',type:'select'},{id:'tags',type:'kinds',params:{keep:['entity']}},{id:'copy',type:'kinds',params:{keep:['image']}},{id:'out1',type:'sink'},{id:'out2',type:'sink'}],edges:[{from:'input',to:'tags'},{from:'input',to:'copy'},{from:'tags',to:'out1'},{from:'copy',to:'out2'}]};
      run={...await api('/pipeline',{asset,graph}),asset};
    }
    const [p,state]=await Promise.all([api('/pipeline/'+run.pipeline),sync()]);
    const asset=state.assets.find(a=>a.id===run.asset);
    if(!asset||!p.quality)throw Error('试批核验需要新版服务。请重启新版工作台。');
    await loadAsset(asset);
    trialNames.set(p.pipeline,kind==='ink'?'静物插画':'午后静物');
    beforeTrial=saved;$('exitTrial').hidden=false;closeDialog();
    clearBrief();$('ask').value='';$('q').value='';app.filter='all';resetSelection();
    views.clear();undoStack.length=0;activate(p,p.sinks[0].id,p.sinks[0].id,false);show('result');
  }finally{hint.textContent=message}
}
function canReuse(p){return p.reusable||!!(window.site&&p.reusable_sinks?.length)}
async function reuseFlows(){
  const {lines,label}=anchor(),asset=app.asset.id;
  if(!lines.length||(window.site&&!app.picked.size))return toast('先选择素材。');
  const state=await sync(),d=modal('套用旧 Flow');
  d.append(el('p',`${app.asset.name} / ${label} · 仅本机试算，不沿用确认或授权。`));
  const available=state.pipelines.filter(canReuse);
  if(!available.length)d.append(el('p','暂无可复用的流程。可以先用插画试一批，再回到这里。'));
  for(const p of available){
    const source=state.assets.find(a=>a.id===p.asset);
    async function apply(sink){
      const saved=await api(`/pipeline/${p.id}/reuse`,{asset,lines,sink}),copy=await api('/pipeline/'+saved.pipeline);
      closeDialog();activate(copy,copy.sinks[0].id,copy.sinks[0].id);show('result');
    }
    const name=source?.name||'历史方案',info=`${modes[p.role]||'本机'} · ${p.id.slice(0,8)} · ${p.approved?'已确认':'草稿'}`;
    if(!window.site||!p.reusable_sinks?.length||(p.reusable&&p.reusable_sinks.length===1)){
      const use=choice(name,info,'flow',()=>apply());use.dataset.reuse=p.id;d.append(use);continue
    }
    const card=el('section','','reuseOptions'),actions=el('div','','row');
    card.append(el('b',name),el('small',info),actions);d.append(card);
    if(p.reusable){const all=button('全部出口',()=>apply(),'outline');all.dataset.reuse=p.id;actions.append(all)}
    for(const sink of p.reusable_sinks){
      const pos=p.sinks?.indexOf(sink)??-1,label=pos<0?sink:`${String.fromCharCode(65+pos)} · ${sink}`;
      const one=button('仅套用 '+label,()=>apply(sink),'outline');
      one.dataset.reuse=p.id;one.dataset.sink=sink;actions.append(one)
    }
    if(!p.reusable)card.append(el('small','其他出口依赖原图编号，不能跨批次套用。'))
  }
}
function flowRibbon(){
  const box=$('activePlan'),cur=activeDraft();box.replaceChildren();
  const lib=app.tab==='library';box.hidden=!lib&&(app.tab==='graph'||!!cur?.plan.quality);if(box.hidden)return;
  if(lib){
    if(window.site){box.hidden=true;return}
    box.append(button('插画试批',()=>tryBatch('ink'),'quickInk','photo'),button('静物试批',()=>tryBatch('photo'),'quickPhoto'));
    if(!demo()&&app.state.pipelines.some(p=>p.reusable))box.append(button('套用旧 Flow',reuseFlows,'reuseFlow','replace'));
    if(cur?.plan.quality)box.append(button('核对结果',()=>{activate(cur.plan,cur.branch,cur.nodeId);show('result')},'link','compare'));
    return
  }
  if(!cur){box.append(button('查看处理流程',openGraph,'','flow'),el('small','尚未生成方案'));return}
  const p=cur.plan,ids=p.paths.find(x=>x.sink===cur.branch).nodes;
  box.append(button(`Graph · ${p.stats.images} 项`,openGraph,'','flow'));
  for(const id of ids){const step=p.graph.nodes.find(n=>n.id===id);box.append(icon('right'),button(step.type==='sink'?`输出 ${p.sinks.findIndex(s=>s.id===id)+1}`:names[step.type],()=>present(p,cur.branch,id),id===cur.nodeId?'cursor':''))}
  if(p.sinks.length>1)box.append(el('small',p.sinks.length+' 路'));
}
function emptyGraph(lines){
  // Unsaved draft: unlike a real plan it has no version, export, charge or external authority.
  const rows=app.rows.filter(r=>lines.includes(r.line));
  const inputs=rows.map(r=>({line:r.line,count:r.items.length,sample:r.items.map(i=>i.text)}));
  const sample={total:inputs.reduce((n,r)=>n+r.count,0),empty:inputs.filter(r=>!r.count).length,affected:[],samples:inputs};
  const graph={nodes:[{id:'input',type:'select',params:{lines}},{id:'out1',type:'sink',params:{}}],edges:[{from:'input',to:'out1'}]};
  present({scratch:true,role:'sample',approved:false,shared:[],graph,paths:[{sink:'out1',nodes:['input','out1']}],sinks:[{id:'out1'}],stats:{images:rows.length},inspection:{input:sample,out1:sample},results:{out1:rows.map(r=>({...r,annotations:r.items}))}},'out1','input');
  $('source').textContent=app.asset.name+' / '+rows.length+' 项 · 待规划';$('ask').focus()
}
async function restoreGraph(onlyLines=null){
  // First navigation from the home desk may still be restoring this thread.
  if(threadNav&&!onlyLines&&chat.active?.loading)await chat.active.restoring;
  const cur=onlyLines?views.get(scopeKey(onlyLines)):activeDraft();
  if(cur){activate(cur.plan,cur.branch,cur.nodeId);show('graph');return}
  const lines=onlyLines||anchor().lines;
  if(!lines.length){toast('当前筛选为空，请先选素材。');return}
  if(!demo()){
    // The current conversation owns its version. A matching selection alone
    // is not permission to attach the most recent run from another chat.
    if(threadNav){
      const c=chat.active;
      if(!onlyLines&&c?.loading)return toast('正在读取对话，请在读取完成后打开 Graph。');
      if(!onlyLines&&(c?.loadError||c?.unreadGraph))return toast('请先在对话中重新读取已保存的记录。');
      emptyGraph(lines);return
    }
    const last=(await sync()).pipelines.find(p=>p.asset===app.asset.id&&scopeKey(p.lines||app.rows.map(r=>r.line))===scopeKey(lines));
    if(last){const p=await api('/pipeline/'+last.id);if(scopeKey(planLines(p))===scopeKey(lines)){present(p);return}}
    emptyGraph(lines);return
  }
  const data=await api('/examples/preview',{
    nodes:[{id:'input',type:'select',params:{lines}},{id:'tags',type:'kinds',params:{keep:['entity']}},
      {id:'rename',type:'glossary',params:{map:{'马克杯':'杯具','咖啡杯':'杯具'}}},{id:'out1',type:'sink'},{id:'out2',type:'sink'}],
    edges:[{from:'input',to:'tags'},{from:'tags',to:'out1'},{from:'tags',to:'rename'},{from:'rename',to:'out2'}]
  });present({...data,role:'sample',shared:[],approved:false});$('reply').hidden=true
}

// One immutable submission. Only an explicit review click may change the open collection.
let localBatch=null;
function resetMediaBatch(){
  localBatch=null;
  $('batchBar').replaceChildren();$('batchBar').hidden=true
}
function batchSummary({generated,reused,failed,charged}){
  if(window.site?.pilot)return `新标 ${generated} · 复用 ${reused} · 缺口 ${failed} · 实扣 ${charged} 点`;
  return `新标 ${generated} · 复用 ${reused} · 失败 ${failed}`
}
function batchDownload(asset,count){
  const get=button('下载标注',async()=>{
    const space=app.state.space;
    get.disabled=true;
    try{
      const blob=await api(`/media/${asset}/annotations.zip`,null,'GET',true);
      if(app.token&&app.state?.space===space)saveFile(blob,`gbc-${asset}.zip`)
    }finally{get.disabled=false}
  },'outline batchDownload','download');
  get.title=`整批 ${count} 张 · ZIP 含标注和缺口清单，不扣点`;
  return get
}
async function submitBatch(lines,asset=app.asset.id){
  if(!app.token||asset!==app.asset.id||localBatch?.pending||!lines.length||lines.join()!==selected().map(i=>app.rows[i].line).join())return;
  const job=localBatch={asset,name:app.asset.name,space:app.state.space,lines,pending:true};
  renderBatch();
  // One in-flight reading; only the ledger knows what was held after cache hits.
  const heldCheck=site.pilot?setTimeout(()=>{
    if(localBatch===job&&app.token&&app.state?.space===job.space)void window.wallet?.refresh()
  },400):null;
  try{
    const result=await api('/media/annotate-batch',{asset:job.asset,lines});
    if(!result.asset||result.rows?.length!==lines.length||result.stats?.total!==lines.length||
       (site.pilot&&(!Number.isSafeInteger(result.stats.charged)||result.rows.some((row,i)=>row.line!==lines[i]))))
      throw Error('未收到完整批次回执，请先核对素材集。');
    job.result=result
  }catch(e){
    job.error=e.message;
    if(site.pilot&&e.status===409&&e.message.includes('点数不足'))job.error+='。请减少选图，或点顶栏点数 → 刷新。'
  }finally{clearTimeout(heldCheck)}
  if(localBatch!==job||!app.token||app.state?.space!==job.space)return;
  job.pending=false;
  renderBatch();
  if(site.pilot)void window.wallet?.refresh();
  if(app.tab!=='library'||$('modal').open||$('stage').hidden||app.asset.id!==asset||(!site.pilot&&job.error))
    toast(job.error||`${site.pilot?'通用 GBC':'本机底标'} · ${batchSummary(job.result.stats)}，回图库查看`)
}
async function openBatch(job){
  const asset=(await sync()).assets.find(a=>a.id===job.result.asset);
  if(!asset)throw Error('未找到这批结果，请检查素材集。');
  await openCollection(asset,true);
  job.opened=true;renderBatch()
}
function renderBatch(){
  const bar=$('batchBar');if(!window.site||!bar)return;
  bar.replaceChildren();bar.setAttribute('aria-live','polite');
  const job=localBatch,real=!demo()&&app.rows.length;
  const rows=selected().map(i=>app.rows[i]);
  const lines=rows.map(r=>r.line),same=job?.asset===app.asset.id&&job.lines.join()===lines.join();
  if(site.pilot){
    const remove=$('remove');
    if(!remove.closest('#library')){
      $('album').after(remove);remove.textContent='移除本批';
      wire('remove',()=>{
        const {id,name}=app.asset;
        confirmBox('移除整批素材？',`将移除「${name}」全部 ${app.rows.length} 项，不限于所选。已被方案引用的批次不能移除。`,'移除',async()=>{
          await api('/asset/'+id,null,'DELETE');
          if(localBatch?.asset===id||localBatch?.result?.asset===id)resetMediaBatch();
          await sync();await loadAsset(guest);closeDialog()
        })
      })
    }
    remove.disabled=!!job?.pending&&job.asset===app.asset.id;
    if(real&&app.rows.every(r=>r.media))pilotBatchBar(bar,rows,lines,same);
    if(real&&lines.length&&app.state.pipelines.some(canReuse))bar.append(button(`套用旧 Flow · 已选 ${lines.length} 项`,reuseFlows,'reuseFlow','replace'));
    bar.hidden=!bar.childElementCount;return
  }
  const canRun=real&&rows.every(r=>r.media)&&rows.some(r=>!r.media.gbc_error&&r.media.gbc_state!=='complete');
  if(job?.pending){
    bar.append(el('b',`本机底标处理中 · ${job.lines.length} 张`),el('small',`${job.name} · 可继续浏览`))
  }else{
    if(job?.result&&(same||!job.opened)){
      const review=button(`查看汇总 · ${job.lines.length} 张`,()=>openBatch(job),'primary batchReview','eye');
      review.title=job.name;bar.append(review,el('small',batchSummary(job.result.stats),'batchStats'))
    }
    if(canRun&&!(same&&job.result)){
      if(!app.state.gbc_local)bar.append(el('small','本机底标服务未启用，可浏览已有标注。'));
      else if(lines.length>20)bar.append(el('small','请选择至多 20 张运行本机底标。'));
      else{
        // Do not return the long request to task(): the gallery must stay interactive.
        const run=button(`本机标注已选 ${lines.length} 张`,()=>{void submitBatch(lines)},bar.childElementCount?'outline batchRun':'primary batchRun','flow');
        run.title='已有底标优先复用，结果另存，不改原图';bar.append(run)
      }
    }
    if(job?.error&&same)bar.append(el('small',job.error,'batchError'))
  }
  if(real&&lines.length&&app.state.pipelines.some(canReuse))bar.append(button(`套用旧 Flow · 已选 ${lines.length} 项`,reuseFlows,'reuseFlow','replace'));
  if(real&&!lines.length&&!bar.childElementCount){
    const missing=app.rows.some(r=>r.media&&!r.media.gbc_error&&r.media.gbc_state!=='complete');
    if(missing||app.state.pipelines.some(canReuse))bar.append(el('small',`先选择素材或全选，再${missing?'运行本机底标':'套用旧 Flow'}。`))
  }
  bar.hidden=!bar.childElementCount
}
// Scope and receipt are separate: a late response never changes the active batch or selection.
function isBatchResult(){
  return app.asset.generated||app.rows.some(r=>r.media?.gbc_error)
}
function pilotBatchBar(bar,rows,lines,same){
  const {id}=app.asset,job=localBatch,source=job?.asset===id,receipt=job?.result;
  const total=app.rows.length,n=rows.length,hidden=n-visible().filter(i=>app.picked.has(i)).length;
  const scope=el('div','','batchScope'),copy=el('div');
  // Gallery cards represent the source, not the new asset. Match by original line, not grid position.
  const saved=source&&receipt;
  for(const card of $('grid').children){
    const r=app.rows[+card.dataset.i],label=card.querySelector('.baseline');
    const entry=saved&&saved.rows.find(row=>row.line===r.line);
    label.textContent=entry?(entry.status==='failed'?'标注失败':'已另存结果'):baseline(r);
    label.classList.toggle('saved',!!entry&&entry.status!=='failed');
    card.title=titleOf(r)+' · '+label.textContent
  }
  copy.append(el('b',`${saved?'原批':'本批'} ${total} 张 · 已选 ${n} 张`+(hidden?`（含筛选外 ${hidden} 张）`:'')));
  scope.append(copy);bar.append(scope);
  if(isBatchResult()){
    const missing=app.rows.filter(r=>!r.has_graph).length;
    copy.append(el('small',`整批 ZIP · 缺口 ${missing} 张 · 下载免费`));
    scope.append(batchDownload(id,total))
  }else if(job?.pending){
    copy.append(el('small',`${source?'本批':'另一批'} ${job.lines.length} 张正在处理，可继续浏览。`))
  }else if(same&&receipt){
    copy.append(el('small','通用 GBC · 已另存结果，原图不变'))
  }else if(!n){
    copy.append(el('small','选择图片或全选，再用通用 GBC 批量标注。'))
  }else if(!app.state.gbc_local||n>20){
    copy.append(el('small',n>20?'每次最多处理 20 张。':'通用 GBC 暂不可用，仍可查看已有标注。'))
  }else{
    const price=app.state.wallet.prices.gbc,unique=new Set(rows.map(r=>r.media.sha)).size;
    copy.append(el('small',`通用 GBC · 最多扣 ${price*unique} 点`),el('small',`新标 ${price} 点/张，同图只计一次。复用、失败免费。`));
    const run=button(`一键处理 ${n} 张`,()=>{void submitBatch(lines,id)},'primary batchRun','flow');
    scope.append(run)
  }
  if(source&&job.error)bar.append(el('small',job.error,'batchError'));
  if(source&&receipt&&receipt.asset!==id){
    const result=el('div','','batchReceipt'),status=el('div');
    status.append(el('b',`结果 ZIP · ${job.lines.length} 张${same?'':'（非当前选区）'}`),el('small',batchSummary(receipt.stats),'batchStats'));
    const review=button('查看标注',()=>openBatch(job),'batchReview','eye');
    const download=batchDownload(receipt.asset,job.lines.length);download.className='primary batchDownload';
    result.append(status,review,download);bar.append(result)
  }
}
function baseline(r){if(r.media?.gbc_error)return '底标失败';return ({complete:'底标完整',unverified:'底标待核',missing:'缺底标'})[r.media?.gbc_state||r.gbc_state]||'未核实'}
function facts(i){
  const r=app.rows[i],meta=r.media;
  const data=el('div','','facts');
  const entries=[['来源',meta?.source||(app.asset.example?'内置示例 · 手工预置':'导入标注')],['分辨率',meta?`${meta.width} × ${meta.height}`:app.asset.example?'418 × 418':'未关联图片']];
  if(meta?.profile)entries.push(['标注配方',meta.profile]);
  if(meta)entries.push(['来源键 / 版本',`${meta.source_key.slice(0,13)} · ${meta.version.slice(0,12)}`],['文件',`${meta.format} · ${Math.ceil(meta.bytes/1024)} KB`]);
  entries.push(['完整 GBC',baseline(r)],['记录',r.items.length?[...new Set(r.items.map(x=>types[x.kind]||x.kind))].join('、'):'暂无标注']);
  for(const [k,v] of entries){const line=el('div','','bar');line.append(el('small',k),el('span',v));data.append(line)}return data
}
function inspectMedia(i,container){
  const r=app.rows[i],panel=el('section','','gbc'),list=el('div','','observations');
  const {entries,frame,controls,bind,hasImage,count,restore}=annotatedPhoto(i,'details');
  const heading=el('div','','bar'),meta=el('details');
  meta.append(el('summary','来源与文件信息 · '+baseline(r)),facts(i));
  heading.append(el('b',count?`${count} 个区域`:`内容标注 · ${r.items.length}`),controls);
  if(container===$('inspector'))controls.append(tool('expand','查看大图',()=>showPhoto(i)));
  panel.append(frame,el('h3',titleOf(r)),heading);
  for(const entry of entries){
    const b=el('button','','observation');b.append(el('small',types[entry.kind]),el('span',entry.texts.join(' · ')));
    if(entry.name!==entry.texts[0])b.lastChild.prepend(el('strong',entry.name+' · '));
    if(entry.links.length)b.append(el('small','关联到 '+entry.links.map(l=>l.text||entries.find(e=>e.vertex===l.target)?.name||'相关对象').join('、')));
    if(entry.bbox&&!hasImage)b.append(el('small','相对坐标 '+entry.bbox.map(n=>Math.round(n*100)+'%').join(' / ')));
    bind(b,entry);list.append(b)
  }
  restore();
  if(!entries.length)list.append(el('p','还没有可复用的标注。'));
  const actions=el('div','','mediaActions');
  if(window.site){
    if(r.media?.gbc_error)list.replaceChildren(el('p','底标失败 · '+r.media.gbc_error,'batchError'))
  }else if(hasImage&&app.state?.vision){
    if(r.media?.profile)actions.append(el('small',`${r.media.source} · ${baseline(r)}`));
    if(r.media?.gbc_state!=='complete'){
      if(!app.state.gbc_local)actions.append(el('small','未启用本机标注服务，可查看已有标注。'));
      else{
        const label=r.media?.gbc_state==='unverified'?'查看或尝试本机标注':'本机 GBC 标注';
        const run=button(label,()=>runLocal(i,run),'primary full annotate','flow');
        actions.append(run)
      }
    }
  }else if(hasImage&&r.media?.gbc_state!=='complete'){
    const run=button('补全此图 GBC…',()=>offerVision(i),'outline full annotate','flow');
    if(entries.length)actions.append(el('small','已有记录不代表完整底标。'));
    actions.append(run)
  }
  if(entries.length)actions.append(button('在 Graph 中检查',()=>reviewObject(i),'outline full toGraph','flow'));
  if(entries.length)actions.append(button(r.has_graph?'导出原始 GBC 图':'导出标注副本',()=>exportRecord(i),'outline full','download'));
  if(!window.site)actions.append(button('带这张图去对话',()=>{closeDialog();app.filter='all';$('q').value='';app.picked=new Set([i]);app.key=i;app.multi=false;show('library');enterChat()},'full','agent'));
  panel.append(list,meta,actions);container.append(panel);
  const focused=list.querySelector('.focus');
  if(focused&&count>5)list.scrollTop=focused.getBoundingClientRect().top-list.getBoundingClientRect().top
}
function mediaDialog(i){
  const library=app.tab==='library',review=window.site&&library;
  const group=library?(review&&app.picked.has(i)?selected():visible()):app.tab==='chat'?chat.context.indices:planLines(plan).map(indexOf);
  const result=review&&localBatch?.result?.asset===app.asset.id?localBatch.result:null;
  const zip=window.site?.pilot&&isBatchResult();
  const box=modal(zip?'通用 GBC · 标注结果':result?'本机底标汇总':'素材详情',true);$('modal').scrollTop=0;$('modal').classList.add('viewer');
  if(result){
    const status=result.rows.find(r=>r.result_line===app.rows[i].line)?.status;
    const summary=el('div','','bar batchSummary');
    summary.append(el('b',batchSummary(result.stats)),el('small',`本图 · ${({generated:'新标',reused:'复用',failed:'失败'})[status]}`));box.append(summary)
  }
  if(zip){
    const download=el('div','','bar batchSummary');
    download.append(el('small',`整批 ${app.rows.length} 张 · ZIP 含缺口清单 · 免费`),batchDownload(app.asset.id,app.rows.length));box.append(download)
  }
  inspectMedia(i,box);
  if(group.length<2||!group.includes(i))return;
  const pager=el('div','','bar batchPager'),pos=group.indexOf(i);
  function go(j){
    if(review){app.key=j;if(app.picked.has(j))selectionUI()}
    mediaDialog(j)
  }
  pager.append(button('上一张',()=>go(group.at(pos-1)),'prevImage','left'),el('small',`${pos+1} / ${group.length}`),button('下一张',()=>go(group[(pos+1)%group.length]),'nextImage','right'));
  if(!review){box.append(pager);return}
  const film=filmstrip(group,go,i);
  group.forEach((j,n)=>{if(app.rows[j].media?.gbc_error)film.children[n].classList.add('failed')});
  pager.children[0].after(film);box.querySelector('.gbc').before(pager);
  film.scrollLeft=film.children[pos].offsetLeft-(film.clientWidth-film.children[pos].clientWidth)/2
}
async function exportRecord(i){
  const row=app.rows[i],a=el('a');
  const data=row.has_graph?await api(`/media/${app.asset.id}/graph/${row.line}`):{key:row.key,annotations:row.items};
  a.href=URL.createObjectURL(new Blob([JSON.stringify(data)+'\n'],{type:'application/x-ndjson'}));
  a.download='jjry-'+row.line+(row.has_graph?'-gbc':'')+'.jsonl';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000)
}
async function mountedSource(){
  if(window.site?.pilot)return;
  const {enabled,items}=await api('/media/source');
  const d=modal('已授权目录');
  if(!enabled||!items.length){d.append(el('p',enabled?'清单暂无图片。':'当前工作区没有可用的本机清单。请在启动时绑定获准目录，或直接添加图片。'),button('添加图片',batchImages,'outline full','photo'));return}
  const selected=new Set(),list=el('div','','sourceFiles');
  const save=button('请选择图片',async()=>{
    const data=await api('/media/source',{ids:[...selected]});await openImported(data.asset)
  },'full primary saveSource');save.disabled=true;
  d.append(el('p','从已授权清单中选取，自动配对同名标注。最多 20 张，不调用模型。'),list,save);
  for(const item of items){
    const label=el('label','','row'),field=el('input');field.type='checkbox';
    field.onchange=()=>{
      if(field.checked&&selected.size>=20){field.checked=false;return}
      if(field.checked)selected.add(item.id);else selected.delete(item.id);
      save.disabled=!selected.size;save.textContent=selected.size?`导入 ${selected.size} 张`:'请选择图片'
    };
    label.append(field,el('span',item.name));list.append(label)
  }
}
function batchImages(){
  if(!app.token)return login(batchImages,true);
  const pilot=window.site?.pilot,d=modal(pilot?'上传图片':'添加图片与标注'),f=el('form','','batchForm');
  if(pilot)d.append(el('p','上传不扣点。每个账号的 WebP 预览合计上限 1 GiB，同图只计一次。下一步可调整选区，再用通用 GBC 一键标注。'));
  else d.append(button('从已授权目录选择…',mountedSource,'full outline openSource','album'));
  d.append(f);
  const add=(label,accept,name)=>{
    const l=el('label',label),n=el('input');n.type='file';n.multiple=true;n.accept=accept;n.id='file-'+name;
    l.append(n);f.append(l);return n
  };
  const img=add('图片 · 1–20 张 JPG / PNG / 静态 WebP','image/jpeg,image/png,image/webp','image');
  const side=add('同名标注 · 可选，可只配一部分','.json,.jsonl','gbc');
  const help=el('small','如 tea.jpg 配 tea.json。每份 JSON / JSONL 仅放一个对象：GBC、caption 或 annotations。请核对方向和裁切。');
  if(pilot){
    const extras=el('details');extras.append(el('summary','已有标注？配对同名文件（可选）'),side.parentElement,help);f.append(extras)
  }else f.append(help);
  const list=el('div','','filePairs'),save=el('button',pilot?'请先选择图片':'建档并查看','full primary');save.id='register';
  f.append(list,el('small','单图 ≤ 10 MiB，整批请求 ≤ 64 MiB。图片只在本机生成预览，不调用模型。'),save);
  const stem=file=>file.name.replace(/\.[^.]+$/,'').normalize().toLowerCase();
  function check(){
    list.replaceChildren();save.disabled=true;$('errors').textContent='';
    if(pilot)save.textContent='请先选择图片';
    const images=[...img.files],notes=[...side.files],names=new Set(images.map(stem)),pairs=new Set(notes.map(stem));
    if(!images.length&&!notes.length)return;
    if(!images.length||images.length>20)return '每批请选择 1–20 张图片。';
    if(names.size!==images.length||pairs.size!==notes.length)return '有重名文件，请给图片及对应标注改成唯一的名称（不含扩展名）。';
    const unknown=notes.find(x=>!names.has(stem(x)));if(unknown)return `「${unknown.name}」没有同名图片，请重选标注。`;
    const large=images.find(x=>x.size>10*1024**2);if(large)return `「${large.name}」超过 10 MiB，请缩小后再试。`;
    if([...images,...notes].reduce((s,x)=>s+x.size,0)>=64*1024**2)return '整批请求超过 64 MiB，请分批添加。';
    list.append(el('b',`${images.length} 张 · 已配对 ${notes.length} · 无标注 ${images.length-notes.length}`));
    for(const file of images){
      const row=el('div','','bar'),pair=notes.find(n=>stem(n)===stem(file));
      row.append(el('span',file.name),el('small',pair?.name||'仅图片'));list.append(row);
      if(pilot)row.append(tool('close',`移除 ${file.name}${pair?' 和对应标注':''}`,()=>{
        for(const input of [img,side]){
          const keep=new DataTransfer();
          for(const item of input.files)if(stem(item)!==stem(file))keep.items.add(item);
          input.files=keep.files
        }
        check()
      },'removeUpload'))
    }
    save.disabled=false;save.textContent=pilot?`上传 ${images.length} 张并查看`:`建档并查看 ${images.length} 张`;
  }
  img.onchange=side.onchange=()=>{$('errors').textContent=check()||''};check();
  f.onsubmit=e=>{e.preventDefault();task(async()=>{
    const error=check();if(error)throw Error(error);if(save.disabled)return;
    const form=new FormData();for(const file of img.files)form.append('images',file);for(const file of side.files)form.append('sidecars',file);
    save.disabled=img.disabled=side.disabled=true;save.textContent=pilot?'正在上传…':'正在本机建档…';
    try{
      const data=await api('/media/batch',form);
      if(pilot&&(!f.isConnected||!$('modal').open))return;
      await openImported(data.asset);
      const notes=app.rows.filter(r=>r.items.length).length;
      if(!window.site||data.dedup||data.duplicates)toast(`${data.dedup?'复用已有素材集':'已入库'} ${data.images} 张 · 有记录 ${notes} 张`+(data.duplicates?` · 跳过重复 ${data.duplicates} 张`:''))
    }finally{img.disabled=side.disabled=false;save.disabled=false;save.textContent=pilot?`上传 ${img.files.length} 张并查看`:'建档并查看'}
  })}
}
async function openImported(id){
  await sync();const asset=app.state.assets.find(a=>a.id===id);if(!asset)throw Error('未找到新版');
  await loadAsset(asset,'upload');closeDialog();
  if(window.site?.pilot){app.picked=new Set(app.rows.keys());app.key=0;app.multi=false}
  search();
  if(!window.site&&app.rows.length===1){app.picked=new Set([0]);selectionUI();if(innerWidth<=680)mediaDialog(0)}
}
async function openCollection(asset,preview=asset.generated){
  await loadAsset(asset,'collection');
  if(preview&&window.site){
    // Viewing a result sets the cursor, never a new selection.
    const first=app.rows.findIndex(r=>r.media?.gbc_state==='complete');
    app.key=app.picked.size?selected()[0]:Math.max(0,first);
    mediaDialog(app.key)
  }else if(preview){app.picked=new Set([0]);app.key=0;selectionUI();mediaDialog(0)}
  else closeDialog()
}
async function runLocal(i,run){
  const label=run.textContent;
  run.disabled=true;run.textContent='正在本机标注这张图…';
  try{
    const result=await api('/media/annotate',{asset:app.asset.id,line:app.rows[i].line});
    const state=await sync(),asset=state.assets.find(a=>a.id===result.asset);
    if(!asset)throw Error('请到素材集中复看本机标注结果。');
    await openCollection(asset,true);
    $('modalTitle').textContent=result.reused?'复用已有标注':'本机 GBC 标注结果'
  }finally{run.disabled=false;run.textContent=label}
}
async function offerVision(i){
  if(!app.token)return login(()=>offerVision(i),true);
  const cfg=await api('/media/provider');if(!cfg.enabled){const d=modal('还没有接入 GBC 服务');d.append(el('p','可以先添加图片和已有的 GBC 文件。要重新标注，请在启动时配置 JJRY_GBC_URL 指向你的单图服务。'),button('导入图片与 GBC',batchImages,'primary full','upload'));return}
  const line=app.rows[i].line,asset=app.asset.id;
  const row=app.rows[i],version=row.media?`版本 ${row.media.version.slice(0,12)}`:'内置示例';
  confirmBox('授权发送 1 张预览？',`仅将「${titleOf(row)}」第 ${line} 项（${version}）的去元数据预览发送至 ${cfg.host}，配方 ${cfg.profile}。服务可能计费。新结果单图另存，需 1 批次，余 ${cfg.asset_slots}/${cfg.max_assets}。未取得完整回执时仍标待核。`,`授权发送 1 张至 ${cfg.host} · ${cfg.profile} · ${version}`,async()=>{
    const dest=asset==='sample'?(await api('/examples/copy',null,'POST')).asset:asset;
    $('errors').textContent='正在标注…';const result=await api('/media/annotate',{asset:dest,line,host:cfg.host,profile:cfg.profile,confirm:true});
    await openImported(result.asset);toast(`${result.reused?'复用已有结果':'已另存新标注'} · ${baseline(app.rows[0])}，原记录不变。`)
  })
}
function saveFile(blob,name){
  const a=el('a');a.download=name;a.href=URL.createObjectURL(blob);a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000)
}
function handoff(previous){
  const d=modal('准备工作包');
  if(demo())d.append(el('p','示例可直接下载标注。要打包自己的图文，请先导入图片、整理并确认结果。'),button('添加图片',batchImages,'full outline','photo'));
  else {
    const pid=plan.pipeline,sink=branch,lines=planLines(plan),label=`${app.asset.name} · ${branchName(sink)} · ${lines.length} 项`;
    d.append(el('p',label),el('small',`方案 ${pid.slice(0,8)} / ${sink} · 包含此输出全部行，不受结果筛选影响。`));
    if(!plan.approved){
      const approve=button(`确认此版本 · ${plan.charge?plan.charge+' 图额度':'免扣'}`,async()=>{await confirmPlan();handoff()},'primary full confirmPackage');
      approve.disabled=plan.charge>app.state.remaining;d.append(el('p',`余 ${app.state.remaining} 图。确认后可选格式并预览，未授权前 Agent 无法领取。`),approve)
    }else{
      const include=el('input'),toggle=el('label','','row');include.type='checkbox';include.checked=previous?.media??lines.some(n=>app.rows[indexOf(n)].media);
      toggle.append(include,'附同名 WebP 预览图（缺图跳过）');
      const clean=el('input'),option=el('label','','row');clean.type='checkbox';clean.id='cleanPackage';clean.checked=previous?.clean??true;
      option.append(clean,'清洗重复项');
      d.append(el('hr'),toggle,option,el('p','关闭后保留重复项，训练标签仍按逗号、顿号拆分。要逐条保留原文，请在结果页直接下载 JSONL。'),el('small','附图仅供核对，非训练原图。'));
      for(const [format,name,info] of [['caption','图文描述','空格分隔'],['tags','训练标签','逗号分隔']]){
        const b=choice(name+' · 生成预览',info+'，不再筛选标签类型','file',async()=>{
          const item=await api(`/packages/${pid}/${sink}`,{format,media:include.checked,clean:clean.checked});packageView(item)
        });b.dataset.format=format;d.append(b)
      }
      d.append(button('本版已有工作包',async()=>{
        const {packages}=await api(`/packages?pipeline=${pid}`),items=packages.filter(x=>x.sink===sink);
        if(!items.length)throw Error('此输出还没有工作包，请先生成预览。');
        const list=modal('本版工作包');list.append(el('p',label));for(const item of items)list.append(choice(packageName(item),`${item.ready}/${item.total} · ${item.shared?'已授权':'仅自己'} · ${item.package.slice(0,8)}`,'album',()=>packageView(item)))
      },'full historyPackage','history'))
    }
  }
  d.append(el('hr'),button('短视频用段清单',cutSheet,'full cuts','list'))
}
function packageName(p){return (p.format==='tags'?'训练标签':'图文描述')+(p.media?' + WebP':' · 仅文本')+(p.clean===true?' · 已去重':p.clean===false?' · 保留重复项':'')}
function packageView(p){
  const d=modal('工作包预览'),scope=`${app.asset.name} / ${branchName(p.sink)} · 方案 ${p.pipeline.slice(0,8)} / ${p.sink}`;
  const title=el('div','','bar packTitle');title.append(el('h3',packageName(p)),el('b',`合格 ${p.ready} / ${p.total}`));
  d.append(el('p',scope),title,el('small',`包内样片 · ${p.media?'预览图非原件 · ':''}${p.shared?'已授权 Agent':'仅自己可取'}`));
  for(const sample of p.preview){
    const row=el('div','','row packItem'),i=indexOf(sample.line),desc=el('div');
    desc.append(el('small',`#${sample.line}　${titleOf(app.rows[i])}`+(sample.width?` · ${sample.width} × ${sample.height}`:'')),el('span',sample.text));
    if(p.media)row.append(image(i));row.append(desc);d.append(row)
  }
  if(p.missing.length){
    const gaps=el('div','','packGaps');gaps.append(el('b',`缺口 ${p.missing.length} 项 · 未装入`));
    for(const m of p.missing)gaps.append(el('small',`#${m.line}　${titleOf(app.rows[indexOf(m.line)])} · `+({empty:'没有可用文字',media:'缺少预览图',unsafe:'内容未通过安全检查'})[m.reason]));d.append(gaps)
  }
  const path='/packages/'+p.package;
  const get=button(`下载 ZIP · ${p.ready} 项 · ${Math.ceil(p.bytes/1024)} KB`,async()=>saveFile(await api(path+'/zip',null,'GET',true),`jjry-${p.package}.zip`),'primary full getPackage','download');
  get.disabled=!p.ready;
  const grant=button(p.shared?'撤回 Agent 取件授权':'授权 Agent 取件…',()=>{
    const change=async()=>packageView(await api(path+'/share',null,p.shared?'DELETE':'POST'));
    if(p.shared)return change();
    confirmBox('仅授权这个工作包？',`${scope}。允许持本工作区 MCP 凭证的客户端领取包 ${p.package.slice(0,8)}，含 ${p.ready} / ${p.total} 项${packageName(p)}及缺口清单。已下载的副本不能收回。`,'授权领取此包',change)
  },'full outline grantPackage','share');grant.disabled=!p.shared&&!p.ready;
  d.append(get,grant);
  if(p.ready&&p.preview.some(s=>app.rows[indexOf(s.line)]?.media?.mount_id)){
    const note=el('details','','localPair');
    note.append(el('summary','在本机核对原件'),el('p','ZIP 不含原件。请在已绑定目录的本机，使用 source.py 的配对功能，以此工作包编号核对版本并导出相对引用。'),el('code',p.package));d.append(note)
  }
  d.append(button('返回格式选择',()=>handoff(p),'full backToFormat','left'))
}
function cutSheet(){
  if(!app.token)return login(cutSheet,true);
  const d=modal('短视频用段清单'),file=el('input'),output=el('section');file.type='file';file.accept='.json';file.id='cutFile';
  const demoSheet={cuts:[{source:'镜头A',version:1,start:0,end:3000},{source:'镜头B',version:2,start:1000,end:5000}],evidence:[{source:'镜头A',version:1,start:0,end:3000},{source:'镜头B',version:2,start:0,end:4100}]};
  d.append(el('p','独立核对源片段与标注覆盖，不使用图库选区，不上传视频。时间为源毫秒，含起点、不含终点。'),el('small','导入含 cuts 和 evidence 的 JSON 清单'),file,
    button('试用示例清单',()=>{file.value='';return inspect(demoSheet,'示例清单')},'outline full sampleCuts','list'),output);
  file.onchange=()=>task(async()=>{
    output.replaceChildren();const input=file.files[0];if(!input)return;
    if(input.size>400000)throw Error('请选择 400 KB 以内的 JSON。');
    let data;try{data=JSON.parse(await input.text())}catch{throw Error('无法读取清单，请检查 JSON。')}
    await inspect(data,input.name)
  });
  async function inspect(data,name){
    output.replaceChildren();const result=await api('/cuts/check',data);
    output.append(el('p',`${name} · 覆盖完整 ${result.ready} / ${result.total}`));
    for(const c of result.cuts){
      output.append(el('b',`${c.source} · v${c.version}　${c.start}–${c.end} ms`),el('small',c.reason==='version'?'来源版本不符':c.gaps.length?'缺口 '+c.gaps.map(g=>g.join('–')).join('、')+' ms':'已覆盖'))
    }
    output.append(button('下载核对清单（含缺口）',()=>saveFile(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}),'jjry-cuts.json'),'full primary getCuts','download'))
  }
}
async function grants(){
  if(!app.token)return login(grants,true);
  const [{assets}]=await Promise.all([api('/headless/grants'),sync()]);
  const d=modal('外部 Agent · MCP');d.append(el('p','直接在自己的 Agent 中选素材、运行、取结果。无需网页派单。内置示例始终可用。'),el('small','这里授权整批标注文本，不开放图片、视觉调用或正式发布。撤回仅阻止后续读取。'));
  for(const a of app.state.assets.filter(a=>!a.example)){
    const title=a.name.endsWith(a.id.slice(0,8))?a.name:`${a.name} · ${a.id.slice(0,8)}`;
    const open=assets.includes(a.id);d.append(choice(title+(open?' · 已授权':''),open?'撤回本批次授权':`允许读取 ${a.images} 项 / ${a.items} 条标注并执行文本处理`,'album',async()=>{
    const change=async()=>{await api('/headless/grants/'+a.id,null,open?'DELETE':'POST');await grants()};
    if(open)return change();confirmBox('授权「'+title+'」？','持本工作区 MCP 凭证的客户端可读取本批所有标注文字和处理结果。','允许此批次',change)
  }))}
}
wire('addImage',batchImages);wire('chatImport',batchImages);wire('mcpPanel',grants);
