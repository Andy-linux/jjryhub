import { useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Download, Expand, Images, ScanLine, Scan, Star, UploadCloud } from 'lucide-react'
import { imageURL, type Item } from './api'

const states = {imported: '已导入', gbc: '已补标', missing: '缺标注', running: '补标中', failed: '补标失败', unknown: '待核销'}
const kinds = {image: '整图', entity: '实体', relation: '关系', composition: '构图'}

export function Importer({create, sample}: {
  create: (files: File[], name: string) => void, sample: () => void
}) {
  const [files, setFiles] = useState<File[]>([])
  const [name, setName] = useState('')
  const [over, setOver] = useState(false)
  return <form className="stack" onSubmit={e => {e.preventDefault(); create(files, name.trim())}}>
    <label className={`drop ${over ? 'over' : ''}`} onDragOver={e => {e.preventDefault(); setOver(true)}}
      onDragLeave={() => setOver(false)} onDrop={e => {e.preventDefault(); setFiles([...e.dataTransfer.files]); setOver(false)}}>
      <input type="file" multiple accept="image/*,.json,.jsonl" onChange={e => setFiles(Array.from(e.target.files ?? []))}/>
      <UploadCloud size={38}/><strong>{files.length ? `已选 ${files.length} 个文件，点击重选` : '点击选择或拖入文件'}</strong>
      <span>1–20 张静图，可附同名 JSON / JSONL 或 manifest.jsonl</span>
    </label>
    {!!files.length && <div className="filelist">{files.map((file, i) => <div key={i}>{file.name}</div>)}</div>}
    <label>任务名称<input maxLength={80} value={name} onChange={e => setName(e.target.value)} placeholder="选填"/></label>
    <div className="line spread"><button type="button" className="quiet" onClick={sample}><Images/>打开样例</button>
      <button className="primary" disabled={!files.length}>创建任务</button></div>
  </form>
}

export function Materials({items, active, selected, preview, select, star, gbc, zip, issues, statuses, back}: {
  items: Item[], active: Item, selected: Set<string>, preview: (id: string) => void,
  issues: Set<string>, statuses: Map<string,string>,back:()=>void,
  select: (ids: string[] | null) => void, star: (id: string) => void, gbc: () => void, zip: () => void
}) {
  const current = useRef<HTMLDivElement>(null)
  const [gaps,showGaps] = useState(false)
  useEffect(() => { current.current?.scrollIntoView({block: 'nearest', inline: 'nearest'}) }, [active.id])
  const stars = items.filter(x => x.starred)
  function toggle(id: string) {
    const next = new Set(selected)
    if (selected.has(id)) next.delete(id)
    else next.add(id)
    select(items.filter(x => next.has(x.id)).map(x => x.id))
  }
  return <aside className="materials panel">
    <div className="heading spread"><button className="quiet" onClick={back}><ChevronLeft/>图库</button><h2>样片</h2><span>已选 {selected.size} / {items.length}</span></div>
    <div className="line rail-tabs"><button aria-pressed={!gaps} onClick={()=>showGaps(false)}>全部 {items.length}</button><button aria-pressed={gaps} disabled={!issues.size && !gaps} onClick={()=>{showGaps(true);if(!issues.has(active.id)&&issues.size)preview([...issues][0])}}>待核对 {issues.size}</button></div>
    <div className="selection line">
      <button onClick={() => select(null)}>全选</button>
      <button onClick={() => select([])}>清空</button>
      <button disabled={!stars.length} onClick={() => select(stars.map(x => x.id))}>选收藏 {stars.length}</button>
    </div>
    <div className="filmstrip">
      {gaps && !issues.size && <small>当前没有待核对项</small>}
      {items.filter(x=>!gaps || issues.has(x.id)).map(x => <div key={x.id} className={`tile ${active.id === x.id ? 'active' : ''}`} ref={active.id === x.id ? current : null}>
        <input type="checkbox" aria-label={`选择 ${x.name}`} checked={selected.has(x.id)} onChange={() => toggle(x.id)}/>
        <button className="preview" aria-label={`查看 ${x.name}`} title={x.name} onClick={() => preview(x.id)}>
          <img src={imageURL(x)} alt=""/>
          <span className="truncate">{x.name}<small className={issues.has(x.id)?'missing':x.state}>{statuses.get(x.id) ?? '未选择'}</small></span>
        </button>
        <button className={`icon ${x.starred ? 'starred' : ''}`} aria-label={`收藏 ${x.name}`} aria-pressed={x.starred} onClick={() => star(x.id)}><Star/></button>
      </div>)}
    </div>
    <div className="materials-actions line">
      <button title="为选区补标" onClick={gbc}><ScanLine/>GBC 补标</button>
      <button title="下载全部标注" onClick={zip}><Download/>标注包</button>
    </div>
  </aside>
}

export function Inspector({item, index, items, preview, expand, reset}: {
  item: Item, index: number, items: Item[], preview: (id: string) => void, expand?: () => void, reset: () => void
}) {
  const [boxes, setBoxes] = useState(true)
  const [focus, setFocus] = useState(-1)
  const list = useRef<HTMLDivElement>(null)
  const anns = item.annotations
  const links = anns[focus]?.links ?? []
  const regions = anns.flatMap(({bbox, text}, i) => {
    if (!bbox) return []
    const [l,t,r,b] = bbox
    return [{i, text, area: (r-l)*(b-t), style: {left: `${l*100}%`, top: `${t*100}%`, width: `${(r-l)*100}%`, height: `${(b-t)*100}%`}}]
  }).sort((a,b) => b.area-a.area)
  function highlight(i: number) {
    setFocus(i)
    list.current?.children[i]?.scrollIntoView({block: 'nearest'})
  }
  return <section className={`inspector ${expand ? '' : 'large'}`}>
    <div className="viewer panel">
      <div className="heading">
        <button className="icon" aria-label="上一张" disabled={!index} onClick={() => preview(items[index-1].id)}><ChevronLeft/></button>
        <span className="fraction">{index+1} / {items.length}</span>
        <button className="icon" aria-label="下一张" disabled={index+1 === items.length} onClick={() => preview(items[index+1].id)}><ChevronRight/></button>
        <div className="grow"/>
        <button className="quiet" aria-pressed={boxes && !!regions.length} disabled={!regions.length} onClick={() => setBoxes(!boxes)}><Scan/>标注框</button>
        {expand && <button className="quiet" onClick={expand}><Expand/>大图</button>}
      </div>
      <div className="stage">
        <div className="picture" style={{width: `min(100cqw, ${100*item.width/item.height}cqh)`, aspectRatio: item.width/item.height}}>
          <img src={imageURL(item)} alt={item.name}/>
          {boxes && regions.map(({i, text, style}) => <button key={i} title={text} aria-label={`标注框 ${i+1}`}
            className={`region ${focus === i ? 'chosen' : links.some(link => link.target === anns[i].vertex) ? 'linked' : ''}`}
            style={style} onClick={() => highlight(i)}><span className="truncate">{text}</span></button>)}
        </div>
      </div>
      <div className="line caption"><strong className="truncate grow" title={item.name}>{item.name}</strong><span>{item.width} × {item.height}</span></div>
    </div>
    <section className="panel source">
      <div className="heading"><h2>源标注 <small>{item.reused?'已复用':states[item.state]} · {anns.length}</small></h2>
        {(item.post_id || item.author_id) && <details className="origin"><summary>来源</summary><small>帖子 {item.post_id || '—'} · 作者 {item.author_id || '—'}</small></details>}
      </div>
      {(item.error || item.state === 'unknown') && <div className="warning line"><span className="grow">{item.error || states[item.state]}</span>{item.state === 'unknown' && <button onClick={reset}>核销</button>}</div>}
      <div className="annotations" ref={list}>
        {!anns.length && <p>{states[item.state]} · 暂无标注内容</p>}
        {anns.map((a, i) => <div key={i} className={focus === i ? 'focused' : ''}>
          <button className="annotation" onClick={() => {setFocus(focus === i ? -1 : i); setBoxes(true)}}>
            <span>{i+1}</span><small>{kinds[a.kind]}</small><span>{a.text}</span>
          </button>
          {(a.links.length > 0 || (focus === i && a.vertex)) && <div className="links">
            {focus === i && a.vertex && <small>节点 {a.vertex}</small>}
            {a.links.map((link, j) => {
              const k = anns.findIndex(x => x.vertex === link.target)
              return <button key={j} disabled={k < 0} onClick={() => {highlight(k); setBoxes(true)}}>{link.text} → {k < 0 ? link.target : `#${k+1}`}</button>
            })}
          </div>}
        </div>)}
      </div>
    </section>
  </section>
}
