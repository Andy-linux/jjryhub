'use strict';
// Pages and graph cursors are projections, not conversation identities. Only the
// selected conversation's turns and composer are projected into app / the DOM.
const threaded=document.documentElement.classList.contains('threads');
const chat={active:null,context:null,lines:[],revision:null,epoch:0};
const conversations=new Map(),selectedChat=new Map();
const chatGroup=()=>JSON.stringify([app.state?.space,app.asset.id,app.mode]);
const threadScope=lines=>chatGroup()+':'+scopeKey(lines);
const canRestore=()=>threaded&&!demo()&&!!app.token;
// The choice lives on this page's conversation, never on the account or disk.
function currentRoute(){
  const r=app.state?.kt_route;
  return r&&['installed','site'].includes(r.source)&&/^[a-f0-9]{32}$/.test(r.id)?r:null
}
const sameRoute=(a,b)=>!!a&&a.source===b?.source&&a.id===b.id;
const routeLabel=r=>!r?'通道不可用':r.source==='installed'?'OC Go · 站主自用':'站点 DeepSeek';
const sameScope=(a,b)=>scopeKey(a)===scopeKey(b);
// Match thread_store._pair, including the numbered options used by “第二个”.
function recentTurns(c){
  return (c.fork?.turns||c.turns).slice(-6).map(({user,assistant,choices})=>{
    if(threaded&&!demo()&&choices?.length){
      const suffix='\n选项：'+choices.map((v,i)=>`${i+1}. ${v}`).join('；');
      assistant=[...assistant].slice(0,600-[...suffix].length).join('')+suffix
    }
    return {user,assistant}
  })
}
const latestGraph=c=>c.turns.findLast(t=>t.pipeline||t.p)||c.seed;
const makeId=()=>crypto.randomUUID();
const starters=[
  ['选片','帮我找出适合做咖啡主题的图片','coffee'],
  ['整理','我有一批老素材，想重新整理一下','organize'],
  ['核对','哪些图片已经有物品标签，哪些还缺？','coverage']
];
function clearBrief(){
  chat.epoch++;chat.active=chat.context=chat.revision=chat.conversation=null;chat.lines=[];
  app.turns=[];$('thread').replaceChildren();$('reply').hidden=true;
}
function snapshot(a=anchor()){
  const cur=activeDraft(),p=app.tab==='chat'&&'base' in a?a.base:a.base||cur?.plan;
  const base=p&&!p.scratch&&sameScope(planLines(p),a.lines)?p:null;
  const viewed=threaded&&!a.node&&base?viewedOutput(base):undefined;
  return {...a,asset:app.asset.id,base,viewed,sink:base?(a.sink||cur?.branch||''):'',node:base&&a.node||null};
}
function newThread(lines,id=makeId()){
  const c={id,asset:app.asset.id,group:chatGroup(),scope:threadScope(lines),lines:[...lines],turns:[],draft:'',history:false,route:null};
  conversations.set(id,c);return c
}
function project(c){
  chat.active=c;chat.conversation=c.id;app.turns=c.turns;
  // The legacy API only accepts history for the visible version. Undo must
  // not leak a later revision or its pending reply into that request.
  if(!threaded&&!demo()&&chat.context?.base?.pipeline){
    const version=chat.context.base.pipeline;
    const end=c.turns.findLastIndex(t=>(t.pipeline||t.base)===version);
    if(end!==c.turns.length-1)app.turns=c.turns.slice(0,end+1)
  }
  chat.lines=recentTurns({...c,turns:app.turns});chat.revision=latestGraph({...c,turns:app.turns})||null;
}
function selectChat(c){
  if(c!==chat.active){
    if(chat.active)chat.active.draft=$('ask').value;
    if(app.keepInput)c.draft=$('ask').value;
    $('ask').value=c.draft;$('reply').hidden=true;chat.epoch++;
  }
  app.keepInput=false;selectedChat.set(c.scope,c);project(c);
}
function useContext(a){
  const scope=threadScope(a.lines);
  let c=selectedChat.get(scope);
  if(!c){
    c=newThread(a.lines);
    if(canRestore()&&a.lines.length)c.restoring=restoreThread(c);
  }
  chat.context=a;selectChat(c);
  return c
}
function wholeContext(lines,p=null){
  return {lines,indices:lines.map(indexOf),asset:app.asset.id,base:p,node:null,sink:'',
    label:(p?'整图':lines.length===app.rows.length?'全部':'已选')+' · '+lines.length+' 项'}
}
function startChat(p=null,fork=null,route=null){
  const a=snapshot(),c=newThread(a.lines);c.fork=fork;c.route=route;c.history=!!fork;
  views.delete(scopeKey(c.lines));undoStack.length=0;
  if(p){c.seed={p,pipeline:p.pipeline};activate(p,'','',false)}
  selectChat(c);enterChat(wholeContext(c.lines,p));$('ask').focus()
}
async function forkAt(t){
  const p=await readGraph(t),c=chat.active;
  const turns=c.turns.slice(0,c.turns.indexOf(t)+1).slice(-6);
  const route=currentRoute(),d=modal('从此版继续');
  d.append(el('p',`另开对话，保留原对话和后续版本。目标：${routeLabel(route)}。选择后不会立即发送。`),
    choice(`带截至此版的 ${turns.length} 轮`,'继承下方问答和这版流程，本页续聊自动带最近最多 6 轮','history',()=>{
      closeDialog();startChat(p,{turns,conversation:c.id,key:t.key},route)
    }),choice('只带这版流程','不继承历史文字，后续默认仅本轮','flow',()=>{closeDialog();startChat(p,null,route)}));
  previewHistory(d,recentTurns({turns}))
}
$('ask').addEventListener('input',()=>{
  if(chat.active){
    chat.active.draft=$('ask').value;
    if(chat.active.failure)chat.active.failure.autoFilled=false
  }
  chat.epoch++
});
function enterChat(a=snapshot()){
  window.site?.workspace();
  useContext(a);app.picking=false;app.tab='chat';$('stage').className='talk';
  for(const id of ['libraryRail','library','middle','details','transcript'])$(id).hidden=true;
  $('q').parentElement.hidden=true;$('lobby').hidden=false;$('chatTab').classList.add('active');
  $('libraryTab').classList.remove('active');$('graphTab').classList.remove('active');
  $('chatSlot').append($('dock'));dock();renderChat();
}
function paintComposer(a){
  a=snapshot(a);
  const c=useContext(a),guide=app.mode==='guide',inChat=app.tab==='chat',active=!!app.pending;
  const view=[app.tab,c.id,a.node,a.base?.pipeline,branch,nodeId,sampleLine].join(':');
  if(view!==chat.view){chat.view=view;chat.epoch++}
  $('recentChats').hidden=demo();
  $('provider').textContent=(guide?(demo()?'示例 · 连接 Agent':'连接 Agent'):modes[app.mode])+' ▾';
  if(window.site&&guide)$('provider').textContent=app.state.kt_enabled?'使用 KT':'模型设置';
  $('provider').classList.toggle('connected',!guide);
  $('provider').title=guide?'连接 KT 助手':'当前：'+modes[app.mode];
  paintProgress();paintNotice(c,a);paintSharing(c,a);
  $('ask').placeholder=active?'可以先写下一句，不会自动发送…':a.node?'想怎么调整这一步？':inChat?(app.turns.length?'补充要求，或者问我为什么这样做…':'说说打算用在哪里，或想找什么样的画面…'):'对这批素材说点什么…';
  $('send').disabled=active||(canRestore()&&app.mode==='kt'&&!currentRoute())||!a.lines.length||!!c.loading||!!c.loadError||!!c.unreadGraph||!!c.failure?.unknown||!!c.failure?.conflict||isDifferentVersion(c,a);
  $('send').title='发送 · Enter';$('agent').hidden=inChat;$('selectMedia').hidden=!inChat;
  $('agent').title='展开需求对话';$('agent').classList.toggle('on',!!app.turns.length);
  $('disclosure').hidden=!guide&&threaded;
  if(window.site?.pilot){
    const offline=!app.state.kt_enabled;
    $('ask').disabled=$('send').hidden=offline;
    if(offline)$('ask').placeholder=demo()?'点选下方示例试用':'对话规划未开启';
    $('provider').title=guide?'对话规划':'DeepSeek · 对话规划';
    if(threaded&&!guide){
      const route=currentRoute();
      $('provider').textContent=route?(route.source==='installed'?'OC Go':'DeepSeek'):'模型设置';
      $('provider').title=routeLabel(route)
    }
    if(guide)$('provider').textContent=offline?(app.state.user.admin?'模型设置':'查看权限'):'使用 DeepSeek';
    $('disclosure').textContent=threaded&&!guide?'':guide?(demo()?'点选示例不外发、不扣点。':'对话规划未开启，不影响通用 GBC 标注。'):
      `仅外发本次文字、步骤类型和统计 · 生成可执行 Flow 扣 ${app.state.wallet.prices.deepseek} 点`;
    return
  }
  $('disclosure').textContent=guide?(demo()?'示例模式 · 连接 KT 后可以自由对话。':'连接 KT 开始对话，外部助手请从 MCP 客户端发起。'):'KT 会收到需求、最近对话、素材统计和步骤参数（可能含词表）。可能计费，不发送图片。';
}
// A server read restores successful turns only. A graph is a separate resource:
// its GET can fail after a billable plan was already committed.
async function readGraph(t){
  const p=t.p||await api('/pipeline/'+t.pipeline);
  const sink=t.sink||p.sinks[t.focus_output-1]?.id||p.sinks.at(-1).id;
  const path=p.paths.find(x=>x.sink===sink)?.nodes||p.paths.at(-1).nodes;
  t.p=p;t.sink=path.at(-1);t.node=path.includes(t.node)?t.node:path.at(-2);
  return p
}
function graphHere(c,t,remember=true){
  activate(t.p,t.sink,t.node,remember);c.unreadGraph=null;
  if(app.tab==='chat')chat.context=wholeContext(c.lines,t.p);
}
async function openTurn(t){
  const p=await readGraph(t);
  if(t===latestGraph(chat.active))chat.active.unreadGraph=null;
  present(p)
}
async function reloadGraph(c){
  const t=latestGraph(c);c.loading='正在打开已建流程…';dock();
  try{await readGraph(t);graphHere(c,t);enterChat(wholeContext(c.lines,t.p))}
  catch(e){c.unreadGraph=e.message}
  finally{c.loading='';dock();renderChat()}
}
const listChats=async asset=>(await api('/threads?asset='+asset)).threads;
async function restoreThread(c,id=c.restoreId){
  c.loading='正在读取对话…';c.loadError='';
  try{
    if(!id)id=(await listChats(c.asset)).find(x=>sameScope(x.lines,c.lines))?.conversation;
    if(!id)return;
    // Pin the requested detail even if this first GET fails before any turns load.
    c.restoreId=id;
    const data=await api('/threads/'+id);
    if(data.asset!==c.asset||!sameScope(data.lines,c.lines)||data.conversation!==id)throw Error('对话选区不一致');
    if(id!==c.id){
      if(conversations.has(id))throw Error('这条对话已在本页打开，请从最近对话切回。');
      conversations.delete(c.id);c.id=id;conversations.set(id,c)
    }
    // A newer conversation head is not proof that this particular send landed.
    const f=c.failure;
    if(f?.unknown){
      if(!data.turns.some(t=>t.key===f.key))return toast('暂未查到交付，不代表失败。请稍后再查，不会自动重发。');
      if(f.autoFilled&&c.draft===f.text){
        c.draft='';
        if(c===chat.active&&$('ask').value===f.text)$('ask').value=''
      }
    }
    // This page's choice covers known turns and its own recovered send, not another tab's replies.
    const known=new Set((c.fork?.turns||c.turns).map(t=>t.key));
    if(f?.unknown)known.add(f.key);
    if(data.turns.some(t=>!known.has(t.key))){c.history=false;c.route=null}
    c.turns=data.turns.map(t=>({...t,by:modes.kt,scope:t.node?'指定步骤':`${c.lines.length} 项`}));
    c.seed=data.pipeline?{pipeline:data.pipeline}:null;
    c.failure=null;c.unreadGraph=null;c.fork=null;
    const t=latestGraph(c);
    if(t){
      c.loading='正在打开已建流程…';
      try{await readGraph(t)}catch(e){c.unreadGraph=e.message}
      if(t.p&&chat.active===c&&!$('stage').hidden&&['library','chat'].includes(app.tab)&&!snapshot().base)graphHere(c,t,false);
    }
  }catch(e){
    if(c.failure?.unknown&&e.status===404)toast('暂未查到交付，请稍后再查。');
    else c.loadError=e.message
  }finally{
    c.loading='';
    if(c===chat.active){project(c);dock();renderChat()}
  }
}
async function resumeChat(item){
  closeDialog();
  const c=conversations.get(item.conversation)||newThread(item.lines,item.conversation);
  selectChat(c);const t=latestGraph(c);
  views.delete(scopeKey(c.lines));undoStack.length=0;
  if(t?.p)activate(t.p,'','',false);
  c.newReply=false;
  const refresh=canRestore()&&item.key&&app.pending?.c!==c&&item.key!==c.turns.at(-1)?.key;
  if(refresh)c.restoring=restoreThread(c,c.id);
  enterChat(wholeContext(c.lines,t?.p));
  if(!refresh&&t?.pipeline&&!t.p&&!c.loading&&!app.pending)return reloadGraph(c);
}
async function recentChats(){
  const d=modal('继续上次对话');
  d.append(el('small',`${app.asset.name} · 选择对话会切换到它的选区，保留当前草稿。`));
  let items=[];
  if(canRestore())d.append(el('small','仅本人可回看 · 每批最近 50 条对话，每条最近 30 轮。'));
  if(canRestore())try{items=await listChats(app.asset.id)}catch(e){d.append(el('p','暂时不能读取记录：'+e.message))}
  for(const c of conversations.values()){
    if(c.group!==chatGroup()||c.loading||items.some(x=>x.conversation===c.id))continue;
    const title=c.turns[0]?.user||c.draft||c.failure?.text||(app.pending?.c===c&&app.pending.text);
    if(title&&(!canRestore()||!c.turns.length||c.failure))items.unshift({conversation:c.id,lines:c.lines,title:title.slice(0,42)})
  }
  if(!items.length)d.append(el('p','本批还没有对话。'));
  for(const item of items){
    const c=conversations.get(item.conversation),when=item.updated?new Date(item.updated*1000).toLocaleString():'本页';
    const group=sameScope(item.lines,chat.active.lines)?'当前选区':`另一个选区 · 第 ${item.lines.slice(0,5).join('、')}${item.lines.length>5?'…':''} 项`;
    const hint=[group,`${item.lines.length} 项`,when,c===chat.active?'当前对话':c?.newReply?'有新回复':''].filter(Boolean).join(' · ');
    d.append(choice(item.title,hint,'agent',()=>resumeChat(item)))
  }
}
function paintSharing(c,a){
  const visible=canRestore()&&app.mode==='kt';
  $('shareLine').hidden=!visible;if(!visible)return;
  const route=currentRoute(),chosen=sameRoute(route,c.route),count=recentTurns(c).length;
  $('contextMode').disabled=!!c.loading||!!app.pending||!route;
  $('contextMode').textContent=!chosen?'选择范围 ▾':!c.history?'仅本轮 ▾':count?`带最近 ${count} 轮 ▾`:'带最近对话 ▾';
  const range=!chosen?(count?`待选是否带最近 ${count} 轮`:'首轮无历史，可选续聊自动带最近 6 轮'):c.history?(count?'附以往问答':'续聊自动带最多 6 轮'):'不附以往问答';
  $('sendScope').textContent=`${routeLabel(route)}：文字、统计${a.base?'、步骤类型与数量':''} · ${range} · 建图最多 ${app.state.wallet.prices.deepseek} 点`;
}
function previewSharing(text=''){
  const c=chat.active,history=recentTurns(c),a=snapshot(),route=currentRoute(),epoch=chat.epoch;
  if(!route||c.loading||app.pending)return;
  const chosen=sameRoute(c.route,route),d=modal(`${text?'发送给 ':'发送范围 · '}${routeLabel(route)}`);
  d.append(el('p','发送输入框文字、所选素材的汇总统计'+(a.base?'和'+(a.node?'指定步骤':'整图')+'的操作类型、标签类别及数量限制':'')+'。不附图片、标注或词表。'),
    el('small',`对话保存在当前账户。成功建图扣 ${app.state.wallet.prices.deepseek} 点，其他回复不扣点。选择只对本页这条对话和此通道有效，随时可改。`));
  if(text)d.append(el('p',text,'sendExcerpt'));
  const set=on=>{
    closeDialog();
    if(chat.active!==c||epoch!==chat.epoch||!sameRoute(route,currentRoute())||app.pending||
        (text&&($('ask').value.trim()!==text||$('send').disabled)))return toast('发送内容或通道已变化，请重新确认。');
    c.history=on;c.route=route;
    if(text)return submitDraft(a,text);
    if(c.failure?.blocked&&c.draft===c.failure.text){c.failure=null;renderChat()}
    dock();$('ask').focus()
  };
  const carry=choice(text?'发送并继续聊':'连续聊',`${history.length?`附下方最近 ${history.length} 轮`:'首轮没有历史'}，之后自动带最近最多 6 轮问答`,chosen&&c.history?'check':'history',()=>set(true));
  if(text)carry.classList.add('continueChat');
  d.append(carry,choice(text?'只发本轮':'仅本轮','现在和之后都不附以往问答，仍沿用所选流程',chosen&&!c.history?'check':'agent',()=>set(false)));
  if(history.length)d.append(el('small','仅选「连续聊」时附以下问答：'));
  previewHistory(d,history)
}
function previewHistory(d,history){
  for(const t of history)d.append(el('p','你：'+t.user+'\nDeepSeek：'+t.assistant,'historyText'))
}
function paintProgress(){
  const req=app.pending,box=$('planning');box.hidden=!req;
  if(!req){box.textContent='';return}
  const elapsed=Math.floor((performance.now()-req.start)/1000);
  box.textContent=`${req.c===chat.active?'':req.scope+' · '}${req.stage} · ${elapsed} 秒`;
}
function isDifferentVersion(c,a){
  const t=latestGraph(c);
  if(!threaded||(!c.turns.length&&!c.seed))return false;
  return (t?.pipeline||null)!==(a.base?.pipeline||null)
}
function fillDraft(text){
  if($('ask').value&&$('ask').value!==text)return toast('输入框已有草稿，请先保留或清空。');
  if(chat.active.failure)chat.active.failure.autoFilled=false;
  chat.active.draft=$('ask').value=text;$('ask').focus();chat.epoch++
}
function paintNotice(c,a){
  const box=$('chatNotice');box.replaceChildren();
  const note=(s,...buttons)=>box.append(el('span',s),...buttons);
  const link=(s,fn)=>button(s,fn,'link');
  if(c.loading)note(c.loading);
  else if(c.loadError)note('对话未读到：'+c.loadError,link('重新读取',()=>restoreThread(c)));
  else if(c.unreadGraph)note('流程已经保存，暂时没能打开。重新读取不扣点。',link('只重载图',()=>reloadGraph(c)));
  else if(isDifferentVersion(c,a)){
    note(a.base?'正在查看其他版本':'对话有新版流程',link('回到最新',()=>resumeChat({conversation:c.id})));
    if(a.base){
      const old=c.turns.filter(t=>t.pipeline===a.base.pipeline);
      box.append(link('从此版继续',()=>old.length===1?forkAt(old[0]):startChat(a.base)))
    }
  }else if(canRestore()&&app.mode==='kt'&&!currentRoute()&&(!c.failure||c.failure.blocked)){
    note(c.failure?'通道已变更或不可用，未发送、未扣点。':'通道不可用，请先刷新。',link('刷新通道',async()=>{await sync();dock();renderChat()}));
    if(c.failure?.blocked)box.append(link('修改原文',()=>fillDraft(c.failure.text)))
  }else if(c.failure){
    const f=c.failure;
    note(f.blocked&&sameRoute(c.route,currentRoute())?'此前未发送，请核对草稿。':f.message,link('修改原文',()=>fillDraft(f.text)));
    if(f.blocked)box.append(link('重新选择',()=>previewSharing()));
    else if(f.unknown)box.append(link('查回执',()=>restoreThread(c,c.id)));
    else if(f.conflict)box.append(link('同步对话',()=>restoreThread(c,c.id)));
    else box.append(link('重试',()=>{
      if($('ask').value&&$('ask').value!==f.text)return toast('草稿已变化。请用发送键提交修改后的内容。');
      fillDraft(f.text);send()
    }))
  }else if(c.route&&!sameRoute(c.route,currentRoute()))note('通道已变更，请重新选择发送范围。');
  else if(c.newReply&&app.tab!=='chat')note('对话有新回复',link('查看',()=>enterChat()));
  else if(c.seed&&!c.turns.length)note(c.fork&&c.history?'从旧版继续 · 不带后续对话':'从此版本新聊 · 不带历史文字');
  box.hidden=!box.childNodes.length;
}
function scrollBrief(){requestAnimationFrame(()=>{const s=$('thread');s.scrollTop=s.scrollHeight})}
function renderChat(){
  if(app.tab!=='chat')return;
  const a=chat.context,c=chat.active,waiting=app.pending?.c===c;
  const empty=!app.turns.length&&!waiting&&!c.failure&&!c.loading;
  c.newReply=false;
  $('opening').hidden=!empty;$('lobby').classList.toggle('talking',!empty);
  $('chatAlbum').replaceChildren(icon('album'),el('span',app.asset.name+(app.asset.example?' · 示例':'')));
  const reel=$('printStrip');reel.replaceChildren();
  const order=[...a.indices];if(order.length===9&&app.asset.example)order.splice(0,9,6,1,0,2,7,5,4,8,3);
  for(const i of order.slice(0,5)){
    const b=button('',()=>showPhoto(i),'print');b.title=titleOf(app.rows[i]);b.setAttribute('aria-label',b.title);
    b.append(image(i));reel.append(b)
  }
  $('lead').textContent=a.node?`已指向「${a.label}」。说说想改的地方。`:a.lines.length?'一批图，两种用途。对照训练标签与整图文案，找出缺件。':'还没有匹配的图片，请先去图库调整筛选。';
  $('tryBatch').hidden=$('tryHint').hidden=!!a.node;
  $('tryHint').textContent='本机固定流程 · 不外发，不扣额度'+(app.token?'':' · 需连接工作区');
  const vision=$('visionStart');vision.replaceChildren();vision.hidden=!app.state?.vision||!!a.node;
  if(!vision.hidden){
    const latest=app.state.assets.find(asset=>asset.generated);
    $('tryBatch').hidden=true;
    $('lead').textContent='点一张图查看已有标注，也可以添加自己的图片。';
    if(latest)vision.append(button('复看本机标注',()=>openCollection(latest),'primary reviewLocal','eye'));
    if(a.indices.length)vision.append(button('查看样片',()=>showPhoto(a.indices[0]),latest?'outline':'primary','photo'));
    vision.append(button('添加图片',batchImages,'outline','upload'));
    if(window.site?.pilot)$('tryHint').textContent='在图库用通用 GBC 标注图片。';
    else if(window.site)$('tryHint').textContent='去图库批量标注 · 自由对话需在设置中开启模型 API。';
    else $('tryHint').textContent=app.state.gbc_local?'仅点击「本机 GBC 标注」时运行单图标注，复看不重跑。':'本机服务未启用，可复看已有标注。'
  }
  const thread=$('thread');thread.replaceChildren();
  for(const t of app.turns){
    const part=el('article','','turn');part.append(el('p',t.user,'fromMe'));
    const by=el('div','','byline');by.append(el('b',t.by),el('span',t.scope));part.append(by,el('p',t.assistant,'fromAgent'));
    if(t.p&&t===latestGraph(c))part.append(proof(t));
    else if(t.pipeline||t.p){
      part.append(button('查看这版流程',()=>openTurn(t),'outline','flow'));
      if(threaded&&t!==latestGraph(c))part.append(button('从此版继续',()=>forkAt(t),'link forkTurn'))
    }
    if(t===app.turns.at(-1)&&!app.pending&&!c.failure&&t.choices?.length){
      const choices=el('div','','answers');for(const c of t.choices){
        const [label,action]=typeof c==='string'?[c,null]:c;
        choices.append(button(label,()=>{if(action)return example(action,label);fillDraft(label);if(!window.site?.pilot&&$('ask').value===label)return send()},'answer'))
      }part.append(choices)
    }thread.append(part)
  }
  if(waiting||c.failure)thread.append(el('p',waiting?app.pending.text:c.failure.text,'fromMe'));
  const ideas=$('ideas');ideas.replaceChildren();ideas.hidden=!empty;
  if(empty&&(demo()||app.state?.kt_enabled)){
    const template=a.node?[['调整','这一步具体改变了什么？','step'],['精简','每张最多保留两条','limit']]:starters;
    for(const [verb,text,which] of template){
      const b=button('',()=>{if(app.mode==='guide'&&demo())return example(which,text);fillDraft(text)},'idea');
      b.dataset.idea=which;b.append(el('span',verb),el('b',text),icon('right'));ideas.append(b)
    }
  }
  if(!empty)scrollBrief();else $('scrollTalk').scrollTop=0;
}
function proof(t){
  const p=t.p,cur=activeDraft();
  const viewing=threaded&&cur&&(cur.plan===p||p.pipeline&&cur.plan.pipeline===p.pipeline);
  const viewed=viewing&&!chat.context.node&&viewedOutput(p);
  const sink=viewed?p.sinks[viewed-1].id:viewing?cur.branch:t.sink;
  const route=p.routing[sink],lines=route.reuse,block=el('div','','proof');
  if(viewed&&p.sinks.length>1){
    const bar=el('div','','answers');
    bar.append(el('small',`正看第 ${p.sinks.findIndex(x=>x.id===sink)+1} 路 ${laneCode(p,sink)} · 当前针对整张图`),
      button('仅改这一路',()=>enterChat({...chat.context,base:p,sink,node:sink,step:p.graph.nodes.find(n=>n.id===sink),label:`仅 ${laneCode(p,sink)} 路 · 输出`}),'link'));
    block.append(bar)
  }
  const path=p.paths.find(x=>x.sink===sink).nodes.map(id=>p.graph.nodes.find(n=>n.id===id));
  const steps=el('div','','route inlineGraph');
  steps.append(button(`${p.stats.images} 项`,()=>present(p,sink,path[0].id),'inputNode','flow'));
  const lanes=el('div','','lanes');
  for(const s of p.sinks){
    const routeIds=p.paths.find(x=>x.sink===s.id).nodes;
    const lane=el('div','','lane'+(s.id===sink?' current':''));
    for(const id of routeIds.slice(1)){
      const n=p.graph.nodes.find(x=>x.id===id);
      const label=n.type==='sink'?`输出 ${p.sinks.indexOf(s)+1} · ${laneCode(p,s.id)}`:n.type==='limit'?`最多 ${n.params.per_image} 条`:n.type==='kinds'?n.params.keep.map(k=>types[k]).join('、')+'标签':names[n.type];
      const b=button(label,()=>present(p,s.id,id),'routeStep');
      b.title=`在 Graph 中打开「${label}」`;lane.append(b)
    }lanes.append(lane)
  }steps.append(lanes);
  const isSearch=path.some(n=>n.type==='match');
  const isCategory=path.some(n=>n.type==='category');
  const groups=[['reuse',isCategory?'复用旧标签':isSearch?'有线索':'复用已有资料'],
    ['keep',isCategory?'本次不动':'未命中'],['review','待复核'],['missing','缺资料']];
  const tally=el('div','','tally');for(const [key,label] of groups){
    if(!route[key].length)continue;
    const b=button(`${label} ${route[key].length}`,()=>{
      app.filter='all';$('q').value='';app.picked=new Set(route[key].map(indexOf));app.key=[...app.picked][0];
      app.multi=true;app.picking=true;show('library');
    },'group');b.title='查看这组素材，选好后回到对话';b.dataset.route=key;tally.append(b)
  }
  block.append(steps,tally);
  const cards=el('div','','evidence');
  for(const line of lines.slice(0,3)){
    const i=indexOf(line),r=p.results[sink].find(x=>x.line===line),old=app.rows[i].items.map(a=>a.text);
    const card=button('',()=>showPhoto(i),'proofItem');card.append(image(i));
    const text=el('div');text.append(el('b',titleOf(app.rows[i])));
    const target=r.annotations.find(a=>!old.includes(a.text))||r.annotations[0];
    if(target){
      const source=isCategory?path.find(n=>n.type==='category').params.terms.find(t=>old.some(s=>s.toLowerCase()===t)):target.original;
      text.append(el('small',source?source+' → '+target.text:target.text));
    }card.append(text);cards.append(card)
  }
  if(lines.length)block.append(cards);
  const warning=[route.review.length?'待复核：有资料，但还不足以判断。':'',route.missing.length?'缺资料：素材已入库，暂无标注。':''].join(' ');
  block.append(el('small',warning||'基于已有记录。','why'),el('small','未调用视觉模型，未修改原件。'));
  const bar=el('div','','answers');
  const open=()=>present(p);
  bar.append(button('看样片与差异',()=>{open();show('result')},'primary','compare'),button('打开 Graph',open,'outline','flow'));
  if(route.missing.length&&(app.asset.example||app.media))bar.append(button('检查缺标图片',()=>mediaDialog(indexOf(route.missing[0])),'outline','photo'));
  block.append(bar);return block;
}
function record(user,assistant,options={}){
  const t={user,assistant,by:modes[app.mode],scope:chat.context.label,...options};
  app.turns.push(t);if(app.turns.length>18)app.turns.shift();
  if(!t.transient){chat.lines.push({user,assistant});chat.lines=chat.lines.slice(-6)}
  if(t.p){
    const p=t.p;t.sink=t.sink||p.sinks.at(-1).id;
    activate(p,t.sink,t.node);t.node=nodeId;
    if(demo()&&!app.history.includes(p)){app.history.unshift(p);app.history.length=Math.min(15,app.history.length)}
    chat.revision=t;
    const ctx=chat.context;
    if(ctx.node){
      const step=p.graph.nodes.find(n=>n.id===ctx.node)||p.graph.nodes.find(n=>n.id===t.sink);
      const count=p.paths.filter(path=>path.nodes.includes(step.id)).length;
      chat.context={...ctx,base:p,step,node:step.id,sink:t.sink,label:nodeTitle(step)+' · '+(count>1?`共用 ${count} 路`:'仅本支')};
    }
    else chat.context={...ctx,base:p};
  }
  dock();renderChat();
}
// Public onboarding uses named, clickable examples only. Free-form text is never sent to the grammar parser.
async function example(which,text){
  if(!demo()||app.mode!=='guide')return;
  const a=chat.context;
  if(which==='organize'){
    const data=await api('/examples/preview',{nodes:[{id:'input',type:'select',params:{lines:a.lines}},{id:'tags',type:'kinds',params:{keep:['entity']}},{id:'copy',type:'kinds',params:{keep:['image']}},{id:'out1',type:'sink'},{id:'out2',type:'sink'}],edges:[{from:'input',to:'tags'},{from:'input',to:'copy'},{from:'tags',to:'out1'},{from:'copy',to:'out2'}]});
    return record(text,'先按两种用途试了一版：物品标签方便检索，整图描述可给设计师选片。缺标的先单独列出。',{p:{...data,role:'sample',approved:false,shared:[]},sink:'out1',choices:[['做商品目录，给杯子加上品类','category'],['给设计师选出咖啡主题的图','coffee'],['先看看哪些缺了物品标签','coverage']]});
  }
  if(which==='step')return record(text,`当前步骤是「${nodeTitle(a.step)}」：${caption(a.step)}。你可以在 Graph 里查看前后的样本。`);
  if(!a.lines.length)return toast('先从图库选一项。');
  const specs={
    coffee:['我按现有描述找咖啡和杯子的线索。这是候选，不代表已经看过原图。','match',{terms:['咖啡','马克杯']}],
    category:['我会用马克杯、咖啡杯的旧标签追加「品类：杯具」，保留原来的名字与描述。','category',{terms:['马克杯','咖啡杯'],value:'杯具'}],
    coverage:['先读已有的物品标签，只有描述、没有标签的单独列出来。','kinds',{keep:['entity']}],
    limit:['每项先展示两条已有描述。','limit',{per_image:2}]
  };
  const [message,type,params]=specs[which];
  const graph={nodes:[{id:'input',type:'select',params:{lines:a.lines}},{id:'action',type,params},{id:'out1',type:'sink'}],edges:[{from:'input',to:'action'},{from:'action',to:'out1'}]};
  const data=a.node?await api('/examples/draft',{text:'每图2条',graph:a.base.graph,anchor:{node:a.node}}):await api('/examples/preview',graph);
  const p={...data,role:'sample',approved:false,shared:[]};
  record(text,message,{p,sink:a.node?a.sink:null,node:a.node,choices:a.node?[]:which==='category'?[['换成咖啡主题选片','coffee']]:[['也看看品类怎么补','category']]})
}
function send(){
  const text=$('ask').value.trim();if(!text||app.pending){$('ask').focus();return}
  const a=snapshot();if(!a.lines.length)return toast('请先选中一些素材。');
  if(app.mode!=='kt'||demo()||!app.token)return providers();
  if($('send').disabled||$('send').hidden)return;
  if(window.site?.pilot&&!threaded){
    const cost=app.state.wallet.prices.deepseek;
    const body=modal('发送给 DeepSeek？');
    body.append(el('p',`仅外发本次文字、步骤类型和统计，不发图片、标注或对话历史。生成可执行 Flow 扣 ${cost} 点，澄清或无结果不扣点，但计入频率。`),
      el('p',text,'sendExcerpt'),button(`确认发送 · 最多 ${cost} 点`,()=>{closeDialog();submitDraft(a,text)},'primary full'),button('取消',closeDialog,'full'));
    return
  }
  if(threaded&&!sameRoute(chat.active.route,currentRoute()))return previewSharing(text);
  submitDraft(a,text)
}
function submitDraft(a,text){
  const c=useContext(a);
  const request={c,text,epoch:chat.epoch,start:performance.now(),stage:'正在发送',scope:`${app.asset.name} · ${a.lines.length} 项`};
  const form={text,asset:c.asset,engine:'kt',consent:true,dialogue:window.site?.pilot?[]:chat.lines,
    anchor:a.node?{base:a.base.pipeline,node:a.node}:{lines:a.lines},flow:a.node?undefined:a.base?.pipeline};
  if(window.site?.pilot){form.key=makeId();form.conversation=c.id}
  if(threaded){
    if(!sameRoute(c.route,currentRoute()))return toast('通道已变化，请重新确认。');
    form.kt_route=c.route;
    if(a.viewed&&form.flow)form.viewed_output=a.viewed;
    form.history_consent=!!(c.history&&(c.turns.length||c.fork));form.parent_key=c.turns.at(-1)?.key||null;
    if(c.fork&&c.history)form.fork_from={conversation:c.fork.conversation,key:c.fork.key}
  }
  if(a.base&&!latestGraph(c))c.seed={p:a.base,pipeline:a.base.pipeline};
  c.failure=null;c.draft='';
  $('ask').blur();$('ask').value='';$('reply').hidden=true;app.pending=request;dock();renderChat();
  // Only the send button waits for KT. Navigation never holds the planning promise.
  void receiveDraft(request,a,form);
}
async function receiveDraft(req,a,form){
  const c=req.c;
  const checkHeld=window.site?.pilot?setTimeout(()=>{if(app.pending===req)void wallet.refresh()},450):null;
  const tick=setInterval(paintProgress,1000);
  let t;
  try{
    const post=api('/draft',form);
    // /draft is atomic: there is no evidence of a distinct build start.
    req.stage=`等待 ${modes.kt} 回复或构建流程`;
    const response=await post;
    if(threaded&&(response.conversation!==c.id||response.key!==form.key))throw Error('回执不匹配');
    t={user:req.text,assistant:response.message,by:modes.kt,scope:a.label,key:response.key,choices:response.choices,
      pipeline:response.pipeline,base:a.base?.pipeline,focus_output:response.focus_output,sink:a.node?a.sink:null,node:a.node};
    if(form.fork_from)c.turns.push(...c.fork.turns);
    c.fork=null;c.turns.push(t);if(c.turns.length>30)c.turns.shift();
    if(t.pipeline){
      req.stage='已构建 · 正在打开流程';paintProgress();
      try{await readGraph(t)}catch(e){c.unreadGraph=e.message}
    }
  }catch(e){
    const unknown=threaded&&(!e.status||e.status===504);
    const blocked=threaded&&(e.status===412||e.status===403);
    if(blocked){
      c.history=false;c.route=null;
      if(sameRoute(form.kt_route,currentRoute()))app.state.kt_route=null;
      if(!c.draft)c.draft=req.text
    }
    c.failure={blocked,message:blocked?'通道已变更，未发送。请重新选择范围。':unknown?`${e.message} · 未确认交付，请先查回执。`:e.message,unknown,text:req.text,key:form.key,conflict:threaded&&e.status===409};
  }finally{clearInterval(tick);clearTimeout(checkHeld);if(window.site?.pilot)void wallet.refresh()}
  while(busy)await busy;
  app.pending=null;
  const here=c===chat.active,own=here&&req.epoch===chat.epoch&&!$('ask').value&&!$('modal').open&&!$('stage').hidden;
  if(t){
    c.newReply=!own;
    const sameChat=here&&app.tab==='chat'&&a.base?.pipeline===chat.context.base?.pipeline&&!$('stage').hidden;
    if((own||sameChat)&&t.p){graphHere(c,t);if(app.tab!=='chat')show(app.tab==='result'?'result':'graph')}
    else if(own&&!t.pipeline&&app.tab!=='chat')enterChat(a);
  }else if(own||(here&&c.failure?.blocked&&!$('ask').value&&c.draft===req.text)){
    $('ask').value=c.draft=req.text;c.failure.autoFilled=true
  }
  if(!here&&!$('stage').hidden)toast(`「${req.scope}」${t?'有新回复':'未完成'} · 在原素材的${!threaded&&t?.pipeline?'整理记录':'最近对话'}查看`);
  dock();if(here)renderChat();
}

if(!window.site)wire('chatTab',()=>enterChat());
wire('selectMedia',()=>{returnToScope(chat.context);app.picking=true;app.multi=true;show('library')});
wire('chatAlbum',collections);wire('fresh',()=>startChat());wire('recentChats',recentChats);wire('contextMode',previewSharing);
async function boot(){
  if(document.documentElement.classList.contains('site'))return site.boot();
  const code=new URLSearchParams(location.hash.slice(1)).get('pair');
  if(code)history.replaceState(null,'',location.pathname);
  await loadAsset(guest);
  if(code){
    try{
      const result=await api('/pair',{code});app.token=result.token;await sync();
      if(!app.state.vision){
        const sample=await api('/examples/copy',null,'POST');await sync();await loadAsset(app.state.assets.find(a=>a.id===sample.asset))
      }else nav();
      app.mode=app.state.kt_enabled?'kt':'guide';
    }catch(e){toast('快捷连接已过期，可用工作区凭证连接。')}
  }
  enterChat()
}
task(boot);
