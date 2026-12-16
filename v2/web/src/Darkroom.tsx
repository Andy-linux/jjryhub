import {useState, type CSSProperties} from 'react'
import {BookImage, Check, ChevronRight, CircleDot, Download, Folder, FolderOpen, Images, LayoutGrid, List, MessageSquare, Plug, Plus, ScanLine, Star, Tag, Upload, X} from 'lucide-react'
import {imageURL,type Task,type Library} from './api'

export type View = 'desk'|'gallery'|'chat'|'graph'|'review'
interface Workspace {
  library: Library
  open: (id:string)=>void
  add: ()=>void
}
export function Desk({library,open,add,stills,sample,settings,deliveries}:Workspace & {
  stills:()=>void,sample:()=>void,settings:()=>void,deliveries:()=>void
}) {
  const [expanded,set] = useState(false)
  const shared = library.deliveries.filter(d=>d.shared).length
  return <div className="desk"><div className="desk-grid">
    <section className="hero"><div className="line"><span className="eyebrow">◆ 本机工作台</span>静图标注与选材</div>
      <h1>通用 GBC</h1><p>整理整图描述、物体和关系，从同一批素材交付不同结果。</p>
      <div className="line"><button className="primary" onClick={add}><Upload/>导入素材</button><button onClick={sample}><Images/>打开样例</button></div>
      <small>支持已有标注 · 导入不启动模型</small>
    </section>
    <button className="quiet stills" onClick={stills}>
      <span className="prints" aria-hidden="true"><i/><i/><i/></span>
      <span className="line"><BookImage/>浏览示例 · 午后静物</span>
    </button>
    <section className="recents"><div className="line spread"><h2>最近素材集</h2>{library.tasks.length>4 && <button className="quiet" onClick={()=>set(!expanded)}><Folder/>{expanded?'收起':'全部素材集'}</button>}</div>
      {!library.tasks.length && <button className="new-set" onClick={add}><span><Upload/></span><strong>添加第一批图片<small>每批最多 20 张 · JPG、PNG、WebP</small></strong></button>}
      {library.tasks.slice(0,expanded?undefined:4).map(t=><button key={t.id} className="desk-row" onClick={()=>open(t.id)}>
        {t.cover && <img alt="" src={`/api/images/${t.cover}`}/>}<b className="grow truncate">{t.name}<small>{t.count} 张 · v{t.rev}</small></b><ChevronRight/></button>)}
    </section>
    <section className="connections"><div className="line spread"><h2>连接</h2><small>本机工作区</small></div>
      <button className="desk-row" onClick={settings}><span><ScanLine/></span><b className="grow">本机视觉<small>批量补标</small></b><em>{library.gbc?'已配置':'未启用'}</em></button>
      <button className="desk-row" onClick={settings}><span><MessageSquare/></span><b className="grow truncate">规划助手<small className="truncate">{library.model||'可选模型'}</small></b><em>{library.model?'已配置':'本地规则'}</em></button>
      <button className="desk-row" onClick={deliveries}><span><Plug/></span><b className="grow">MCP<small>按交付包授权</small></b><em>{shared?`已授权 ${shared} 包`:'未授权'}</em></button>
    </section>
  </div></div>
}

export function Album({library,task,open}:Omit<Workspace,'add'> & {task:Task}) {
  return <label className="album line"><FolderOpen/><select aria-label="切换任务" value={task.id} onChange={e=>open(e.target.value)}>
    {library.tasks.map(t=><option key={t.id} value={t.id}>{t.name}{library.tasks.some(x=>x.name===t.name && x.id!==t.id)?` · ${t.id.slice(0,5)}`:''}</option>)}
  </select></label>
}

export function Gallery({library,task,open,add,search,clear,review,star,select,mark,zip}:Workspace & {
  task:Task,search:string,clear:()=>void,review:(id:string)=>void,star:(id:string)=>void,
  select:(ids:string[]|null)=>void,mark:()=>void,zip:()=>void
}) {
  const [filter,setFilter] = useState('all')
  const [tag,setTag] = useState('')
  const [cols,setCols]=useState(4)
  const [list,setList]=useState(false)
  const [picking,pick]=useState(false)
  const items=task.items
  const whole=task.config.selection===null
  const selected=new Set(task.config.selection??[])
  const tags = new Map<string,number>()
  for (const item of items) for (const text of new Set(item.annotations.filter(x=>x.kind==='entity').map(x=>x.text))) tags.set(text,(tags.get(text)??0)+1)
  const filters = [
    {id:'all',label:'全部素材',icon:LayoutGrid,rows:items},
    {id:'star',label:'本次收藏',icon:Star,rows:items.filter(i=>i.starred)},
    {id:'missing',label:'缺少标签',icon:Tag,rows:items.filter(i=>!i.annotations.some(a=>a.kind==='entity'))},
    {id:'chosen',label:'当前选区',icon:Check,rows:items.filter(i=>selected.has(i.id))}
  ]
  const word=search.trim().toLowerCase()
  const shown=(filters.find(f=>f.id===filter)?.rows??items).filter(i=>(!tag || i.annotations.some(a=>a.kind==='entity' && a.text===tag)) &&
    (!word || [i.name,i.post_id,i.author_id,...i.annotations.map(a=>a.text)].some(t=>t.toLowerCase().includes(word))))
  function toggle(id:string) {
    const next=new Set(selected)
    if (!next.delete(id)) next.add(id)
    select(items.filter(i=>next.has(i.id)).map(i=>i.id))
  }
  const count=selected.size
  const hidden=count-shown.filter(i=>selected.has(i.id)).length
  const b=task.batch
  return <div className="gallery-layout">
    <aside className="rail">
      <h3>个人工作区</h3>
      <div className="rail-filters">{filters.map(f=><button className={'rail-row '+(filter===f.id?'current':'')} key={f.id} onClick={()=>{setFilter(f.id);setTag('')}}><f.icon/>{f.label}<small>{f.rows.length}</small></button>)}</div>
      <div className="rail-heading line spread">素材集<button aria-label="新建素材集" className="icon" onClick={add}><Plus/></button></div>
      <div className="collections">{library.tasks.map(t=><button className={'rail-row '+(task.id===t.id?'chosen':'')} key={t.id} onClick={()=>open(t.id)}>
        <Folder/><span className="truncate">{t.name}</span><small>{t.count}</small></button>)}</div>
      <div className="rail-heading line spread">标签{tag && <button className="icon" aria-label="取消标签筛选" onClick={()=>setTag('')}><X/></button>}</div>
      {Array.from(tags.entries()).sort((a,b)=>b[1]-a[1]).map(([text,n])=><button key={text} className={'rail-row '+(tag===text?'current':'')} onClick={()=>setTag(tag===text?'':text)}><Tag/><span className="truncate">{text}</span><small>{n}</small></button>)}
      {!tags.size && <small>暂无实体标签</small>}
    </aside>
    <section className="contact">
      <div className="sheet-bar line"><Album task={task} open={open} library={library}/><small>{shown.length} 项</small>
        <div className="grow"/>
        <button className="quiet" onClick={()=>pick(!picking)}>{picking?'完成':'多选'}</button>
        {picking && <><button className="quiet" onClick={()=>select([])}>清空</button><button className="quiet" onClick={()=>select(shown.map(i=>i.id))}>只选可见</button></>}
        {whole && !picking ? <><button className="quiet" onClick={zip} title="下载整批原始标注"><Download/>标注包</button><button onClick={mark}><ScanLine/>GBC 补标</button><button className="quiet" onClick={()=>review(items[0].id)}>复核本批 {items.length} 张</button></> : <button className="quiet" onClick={()=>{select(null);pick(false)}}>全选本批</button>}
        {!list && <input type="range" min={2} max={6} value={cols} onChange={e=>setCols(+e.target.value)} aria-label="每行张数"/>}
        <button className="icon" onClick={()=>setList(!list)} aria-label="切换列表">{list?<LayoutGrid/>:<List/>}</button>
        <button onClick={add}><Plus/>导入</button>
      </div>
      {b && <div className="batch-result">上次补标 {b.total} 张　生成 {b.generated}　复用 {b.reused}　待核 {b.waiting}　失败 {b.failed}</div>}
      <div className="sheet-scroll"><div className={'contact-grid'+(list?' as-list':'')} style={{'--cols':Math.min(cols,Math.max(3,shown.length))} as CSSProperties}>
        {shown.map(i=><article key={i.id} className={'frame'+(selected.has(i.id)?' picked':whole?'':' unpicked')+(picking?' selecting':'')}>
          <button className="frame-open" aria-label={'查看 '+i.name} onClick={()=>picking?toggle(i.id):review(i.id)}>
            <img loading="lazy" src={imageURL(i)} alt=""/>
            <span className="frame-meta line"><span className="grow truncate">{i.name.replace(/\.[^.]+$/,'')}</span>
              {i.error?<span className="missing">待核对</span>:!i.annotations.length?<span className="missing">缺标注</span>:null}
              <small>{String(items.indexOf(i)+1).padStart(2,'0')}</small></span>
          </button>
          <input aria-label={'选择 '+i.name} type="checkbox" checked={selected.has(i.id)} onChange={()=>toggle(i.id)}/>
          <button aria-label={'收藏 '+i.name} onClick={()=>star(i.id)} className={'icon frame-star'+(i.starred?' starred':'')}><Star/></button>
        </article>)}
      </div>{!shown.length && <div className="no-matches">没有匹配的素材 <button onClick={()=>{setFilter('all');setTag('');clear()}}>清空筛选</button></div>}</div>
      {!whole && <div className="scope-bar line"><span className="line"><CircleDot/>已选 {count} / {items.length} 张{hidden>0?`（隐藏 ${hidden}）`:''}</span>
        <button disabled={!count} onClick={mark}><ScanLine/>GBC 补标</button>
        <button className="primary" disabled={!count} onClick={()=>review([...selected][0])}>查看结果<ChevronRight/></button>
      </div>}
    </section>
  </div>
}