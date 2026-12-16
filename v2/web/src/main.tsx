import { useEffect, useRef, useState, type ReactNode } from 'react'
import {createRoot} from 'react-dom/client'
import {Archive, Home, LayoutGrid, MessageSquareText, PackageCheck, RefreshCw, Save, Search, Settings2, Workflow, X} from 'lucide-react'
import {api,ApiError,download,lanes,taskAction,upload,type Config,type Delivery,type Lane,type Library,type Run,type Task} from './api'
import {Importer,Inspector,Materials} from './Materials'
import {Parameters,Results,Summary,type Drafts} from './Results'
import {Deliveries,Freeze,Gbc} from './Tools'
import {Desk,Gallery,type View} from './Darkroom'
import {Graph} from './Graph'
import {Chat} from './Chat'
import {Settings,Usage} from './Settings'
import './style.css'
import './darkroom.css'

const titles = {
  conflict:'任务版本已更新',import:'导入素材',deliveries:'交付记录',freeze:'冻结交付',list:'结果清单',
  gbc:'GBC 补标',reset:'核销未知回执',large:'大图复核',settings:'连接设置',usage:'用量记录',
  A:'A · 出口参数',B:'B · 出口参数'
}
type Panel = keyof typeof titles
const nav = [['desk','工作台',Home],['gallery','图库',LayoutGrid],['chat','对话',MessageSquareText],['graph','Graph',Workflow]] as const
function Modal({panel,close,children,busy}:{panel:Panel,close:()=>void,children:ReactNode,busy:boolean}) {
  const ref=useRef<HTMLDialogElement>(null)
  useEffect(()=>{const dialog=ref.current!;dialog.showModal();return ()=>dialog.close()},[])
  return <dialog ref={ref} className={`modal ${panel}`} aria-label={titles[panel]} onCancel={e=>{e.preventDefault();if(!busy)close()}}>
    <div className="line spread modal-head"><h2>{titles[panel]}</h2><button className="icon" aria-label="关闭" onClick={close} disabled={busy}><X/></button></div>
    <fieldset disabled={busy}>{children}</fieldset>
  </dialog>
}

function App(){
  const [library,setLibrary]=useState<Library>()
  const [task,setTask]=useState<Task>()
  const [latest,setLatest]=useState<Task>()
  const [view,setView]=useState<View>('desk')
  const [focus,setFocus]=useState('')
  const [drafts,setDrafts]=useState<Drafts>({})
  const [panel,setPanel]=useState<Panel>()
  const [busy,setBusy]=useState('')
  const [error,setError]=useState('')
  const [filter,search]=useState('')
  const [message,compose]=useState('')
  const [outlet,setOutlet]=useState<Lane>('A')
  const pending=useRef(false)
  const dirty=Object.keys(drafts).length
  const run:Run=async(label,action)=>{
    if(pending.current)return
    pending.current=true;setBusy(label);setError('')
    try{await action()}catch(err){setError(err instanceof Error?err.message:'请求失败，请检查工作台')}
    finally{setBusy('');pending.current=false}
  }
  function guard(fn:()=>void){if(dirty)setError('请先保存或撤回当前的文本改动。');else fn()}
  function show(next?:Panel){setError('');setPanel(next)}
  function go(next:View){
    guard(()=>{
      if(next!=='desk'&&!task){show('import');return}
      show();setView(next);window.scrollTo(0,0)
    })
  }
  function review(id:string){setFocus(id);show();setView('review');window.scrollTo(0,0)}
  function activate(next:Task,target:View='gallery',id?:string){
    setTask(next);setView(target);setFocus(next.items.find(x=>x.id===id)?.id??next.items[0].id)
    if(next.id!==task?.id){compose('');search('')}
    setLatest(undefined);show();window.scrollTo(0,0)
  }
  function load(id?:string,target:View='gallery',shot?:string){
    run('读取任务',async()=>{
      const state=await api<Library>('state')
      const tid=state.tasks.find(t=>t.id===id)?.id??state.tasks[0]?.id
      if(tid)activate(await api<Task>(`tasks/${tid}`),target,shot)
      setLibrary(state)
    })
  }
  useEffect(()=>{
    const [v,id,shot]=sessionStorage.getItem('jjry:position')?.split(':')??[]
    load(id,(['gallery','review','chat','graph'].includes(v)?v:'desk') as View,shot)
  },[])
  useEffect(()=>{if(task)sessionStorage.setItem('jjry:position',`${view}:${task.id}:${focus}`)},[view,task,focus])
  useEffect(()=>{
    if(!dirty&&!busy)return
    function warn(event:BeforeUnloadEvent){event.preventDefault();event.returnValue=true}
    window.addEventListener('beforeunload',warn);return ()=>window.removeEventListener('beforeunload',warn)
  },[dirty,busy])
  function create(files?:File[],name?:string,example='sample'){
    run('创建任务',async()=>{
      const data=files && upload(files)
      if(name)data?.append('name',name)
      const next=await api<Task>(files?'import':example,'POST',data)
      activate(next)
      const summary={id:next.id,name:next.name,rev:next.rev,count:next.items.length,cover:next.items[0].id}
      setLibrary({...library!,tasks:[summary,...library!.tasks]})
    })
  }
  function change(action:string,data:object,done?:()=>void,base=task!){
    run(action==='annotate'?'本机正在补标，请稍候':action==='ask'?'助手正在调查与试算':'保存中',async()=>{
      let next:Task
      try{next=await taskAction(base,action,data)}
      catch(err){
        if(dirty&&err instanceof ApiError&&err.status===409){setLatest(await api<Task>(`tasks/${base.id}`));show('conflict');return}
        throw err
      }finally{
        if(action==='ask'||action==='annotate'){
          const state=await api<Library>('state').catch(()=>null)
          if(state)setLibrary(state)
        }
      }
      setLibrary(s=>s && {...s,tasks:s.tasks.map(t=>t.id===next.id?{...t,rev:next.rev}:t)})
      setTask(next);setDrafts({});show();done?.()
    })
  }
  function edit(patch:Partial<Config>){change('edit',{config:{...task!.config,...patch}})}
  function update(lane:Lane,text?:string){
    const copy={...drafts,[focus]:{...drafts[focus]}}
    if(text===undefined)delete copy[focus][lane];else copy[focus][lane]=text
    if(!Object.keys(copy[focus]).length)delete copy[focus]
    setDrafts(copy)
  }
  function save(base:Task){
    const edits={...base.config.edits}
    for(const [id,entry] of Object.entries(drafts)){
      if(Object.values(entry).some(text=>!text.trim())){setFocus(id);show();setError('人工文本不能为空，请填写或撤回。');return}
      edits[id]={...edits[id],...entry}
    }
    change('edit',{config:{...base.config,edits}},()=>setLatest(undefined),base)
  }
  function restore(lane:Lane){
    const edits=structuredClone(task!.config.edits);delete edits[focus][lane]
    if(!Object.keys(edits[focus]).length)delete edits[focus]
    edit({edits})
  }
  function freeze(lane:Lane,media:boolean){
    run('生成交付包',async()=>{
      const d=await taskAction<Delivery>(task!,'freeze',{lane,media})
      setLibrary({...library!,deliveries:[d,...library!.deliveries.filter(x=>x.id!==d.id)]});show('deliveries')
    })
  }
  function confirm(lane:Lane){guard(()=>{setOutlet(lane);show('freeze')})}
  const item=task?.items.find(x=>x.id===focus)
  const selected=new Set(task?.config.selection??task?.items.map(x=>x.id))
  const selection=task?.items.filter(x=>selected.has(x.id))??[]
  const inspector=task&&item&&{item,items:task.items,index:task.items.indexOf(item),preview:setFocus,reset:()=>guard(()=>show('reset'))}
  const previous=task?.previous?{...task,...task.previous}:undefined
  const issues=new Set<string>(), statuses=new Map<string,string>()
  for(const i of selection){
    const rows=lanes.map(l=>task!.results[l].rows.find(r=>r.id===i.id))
    const problem=rows.find(r=>r?.status==='missing'||r?.status==='review')
    if(problem||i.error)issues.add(i.id)
    statuses.set(i.id,i.error?'需核对回执':problem?.reason??(rows.every(r=>r?.status==='ready')?'两路可用':rows.map((r,n)=>r?.status==='ready'?`${lanes[n]} 路可用`:'').join('')||'未入选'))
  }
  const prompt=busy?<div className="status" role="status">{busy}…</div>:error&&<div role="alert" className="warning line"><span className="grow">{error}</span>
    {task && !dirty && <button onClick={()=>load(task.id,view,focus)}>刷新</button>}<button className="icon" aria-label="忽略提示" onClick={()=>setError('')}><X/></button></div>
  const shared={open:(id:string)=>guard(()=>load(id)),add:()=>guard(()=>show('import'))}
  const commands={star:(item_id:string)=>guard(()=>change('star',{item_id})),select:(selection:string[]|null)=>guard(()=>edit({selection})),zip:()=>run('下载中',()=>download(`tasks/${task!.id}/annotations.zip`,'annotations.zip'))}
  const active=view==='review'?'gallery':view
  const mark=()=>guard(()=>show('gbc'))
  return <>
    <fieldset className="app" disabled={!!busy}>
      <header className="line">
        <button className="brand line quiet" aria-label="JJRY Hub · 暗房" onClick={()=>go('desk')}><i/>JJRY <span>暗房</span></button>
        <nav>{nav.map(([id,label,Icon])=><button className="quiet" key={id} aria-current={active===id?'page':undefined} onClick={()=>go(id)}><Icon/>{label}{id==='chat'&&task?.proposal&&<i/>}</button>)}</nav>
        <div className="grow"/>
        {view==='gallery'&&<label className="search line"><Search/><input type="search" aria-label="搜索" placeholder="搜索素材或标签" value={filter} onChange={e=>search(e.target.value)}/></label>}
        {library&&<div className="tools line">
          <button className="icon" title="交付记录" aria-label="交付记录" onClick={()=>show('deliveries')}><Archive/></button>
          <button className="usage-btn" aria-label="用量记录" onClick={()=>show('usage')}><span>GBC {library.calls.vision} · 模型 {library.calls.plans}</span>用量</button>
          <button className="settings-btn" aria-label="连接设置" onClick={()=>show('settings')}><Settings2/><span>连接设置</span></button>
        </div>}
      </header>
      {!library&&!busy&&<button onClick={()=>load(undefined,'desk')}>重新连接</button>}
      {library&&view==='desk'&&<Desk {...shared} library={library} stills={()=>create(undefined,undefined,'stills')} sample={()=>create()} settings={()=>show('settings')} deliveries={()=>show('deliveries')}/>}
      {library&&task&&view==='gallery'&&<Gallery key={task.id} {...shared} {...commands} library={library} task={task} search={filter} clear={()=>search('')} review={review} mark={mark}/>}
      {task&&library&&view==='chat'&&<Chat key={task.id+library.route} {...shared} text={message} setText={compose} task={task} library={library} review={review} graph={()=>go('graph')} gallery={()=>go('gallery')} ask={(data,clear)=>change('ask',data,clear)} decide={accept=>change('decide',{accept})}/>}
      {task&&view==='graph'&&<Graph task={task} focus={focus} previous={previous} onFocus={setFocus} onSettings={show} onReview={()=>review(focus)} onFreeze={confirm} onBack={()=>go('gallery')}/>}
      {task&&inspector&&view==='review'&&<main className="proof" key={task.id}>
        <Materials {...commands} items={task.items} active={inspector.item} selected={selected} preview={setFocus} gbc={mark} back={()=>go('gallery')} issues={issues} statuses={statuses}/>
        <Inspector key={focus} {...inspector} expand={()=>show('large')}/>
        <Results task={task} id={focus} draft={drafts[focus]} update={update} restore={l=>guard(()=>restore(l))} settings={lane=>guard(()=>show(lane))} list={()=>show('list')} previous={previous}/>
        <div className="proof-actions line"><small className="grow">已保存 v{task.rev}</small><button className="icon" aria-label="重新读取任务" onClick={()=>guard(()=>load(task.id,view,focus))}><RefreshCw/></button>
          <button className="primary" onClick={()=>confirm('A')}><PackageCheck/>冻结交付</button></div>
      </main>}
      {!!dirty&&<div className="draftbar line"><span>{dirty} 张待保存</span><button className="primary" onClick={()=>save(task!)}><Save/>保存修改</button></div>}
    </fieldset>
    {!panel&&prompt&&<div className="toast">{prompt}</div>}
    {panel&&library&&<Modal key={panel} panel={panel} busy={!!busy} close={()=>show()}>
      {prompt}
      {panel==='import'&&<Importer create={create} sample={()=>create()}/>}
      {panel==='settings'&&<Settings library={library} run={run} save={s=>{setLibrary(s);show()}}/>}
      {panel==='usage'&&<Usage library={library}/>}
      {panel==='deliveries'&&<Deliveries deliveries={library.deliveries} run={run} shared={(id,shared)=>setLibrary({...library,deliveries:library.deliveries.map(d=>d.id===id?{...d,shared}:d)})}/>}
      {task&&<>
        {panel==='conflict'&&latest&&<div className="stack"><p>没有覆盖其他窗口的修改。请核对 v{latest.rev} 后再应用。</p>
          {latest.items.filter(x=>drafts[x.id]).map(x=><section className="summary" key={x.id}><strong>{x.name}</strong>{lanes.filter(l=>drafts[x.id][l]!==undefined).map(l=>{
            const row=latest.results[l].rows.find(r=>r.id===x.id)
            return <div className="line-text" key={l}><small>{l} 当前结果</small><p>{row?.text||row?.reason||'未选择'}</p><small>{l} 草稿</small><p>{drafts[x.id][l]}</p></div>
          })}</section>)}<button className="primary" onClick={()=>save(latest)}>用草稿更新对应文本</button></div>}
        {panel==='large'&&inspector&&<Inspector key={focus} {...inspector}/>}
        {panel==='freeze'&&<Freeze initial={outlet} task={task} selected={selection} freeze={freeze}/>}
        {panel==='gbc'&&<Gbc items={selection} available={library.gbc} annotate={ids=>change('annotate',{ids})}/>}
        {panel==='reset'&&<div className="stack"><strong>{item?.name}</strong><p>先核对本机 GBC 记录。核销后允许再次发送。</p><button className="primary" onClick={()=>change('reset',{item_id:focus,pending_key:item?.pending_key})}>已核对，确认核销</button></div>}
        {(panel==='A'||panel==='B')&&<Parameters initial={task.config[panel]} apply={s=>edit({[panel]:s})}/>}
        {panel==='list'&&<Summary task={task} previous={previous} jump={review}/>}
      </>}
    </Modal>}
  </>
}
createRoot(document.getElementById('root')!).render(<App/>)
