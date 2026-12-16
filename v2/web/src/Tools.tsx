import {useState} from 'react'
import {Copy,Download,KeyRound,Unplug} from 'lucide-react'
import {api,download,lanes,upload,type Delivery,type Item,type Lane,type Run,type Task} from './api'

export function Gbc({available, items, annotate}: {available:boolean,items:Item[],annotate:(ids:string[])=>void}) {
  const [onlyMissing, setOnlyMissing] = useState(items.some(x=>!x.annotations.length))
  const pending=items.filter(x=>x.state!=='unknown' && x.state!=='running' && (!onlyMissing||!x.annotations.length))
  const unknown=items.filter(x=>x.state==='unknown')
  return <div className="stack">
    <strong>已选 {items.length} 张 · 本次处理 {pending.length} 张</strong>
    <label className="line"><input type="checkbox" checked={onlyMissing} onChange={e=>setOnlyMissing(e.target.checked)}/>只补没有标注的图片</label>
    <small>{pending.map(i=>i.name).join('、')}</small>
    <p>仅将上述图片的预览送到本机 GBC。按内容和配方复用，补标成功后保留原始导入资料。</p>
    {!!unknown.length && <div className="warning">待核对：{unknown.map(x=>x.name).join('、')}。请在源标注核销或移出选区。</div>}
    {!available && <div className="warning">当前未启用 GBC。先关闭工作台，再用 vision.cmd 启动。</div>}
    <button className="primary" disabled={!available||!pending.length||!!unknown.length} onClick={()=>annotate(pending.map(x=>x.id))}>确认补标 {pending.length} 张</button>
  </div>
}

export function Freeze({task,selected,freeze,initial}:{task:Task,selected:Item[],freeze:(lane:Lane,media:boolean)=>void,initial:Lane}) {
  const [lane,setLane]=useState(initial)
  const [media,setMedia]=useState(false)
  const {ready,total,shortage,rows}=task.results[lane]
  const pending=selected.some(x=>x.state==='unknown'||x.state==='running')
  return <div className="stack">
    <strong>{task.name} · v{task.rev}</strong>
    <div className="pair">{lanes.map(l=><button key={l} aria-pressed={lane===l} onClick={()=>setLane(l)}>出口 {l}</button>)}</div>
    <div>{ready} / {total} 张可用{shortage>0 && `，距目标还差 ${shortage} 张`}。仅打包可用项，后续修改不影响此版本。</div>
    {ready<total && <details><summary>未打包 {total-ready} 张</summary>{rows.filter(r=>r.status!=='ready').map(r=><p key={r.id}>{selected.find(i=>i.id===r.id)?.name} · {r.reason}</p>)}</details>}
    <label className="line"><input type="checkbox" checked={media} onChange={e=>setMedia(e.target.checked)}/>附带 WebP 预览图（非原件）</label>
    {pending?<small className="warning">选区含补标中或待核销项，请先处理或取消勾选。</small>:!ready && <small className="warning">此出口没有可用结果。</small>}
    {task.proposal && <small className="warning">请在对话中先应用或放弃待定提案。</small>}
    <button disabled={pending||!ready||!!task.proposal} className="primary" onClick={()=>freeze(lane,media)}>确认冻结</button>
  </div>
}

export function Deliveries({deliveries,run,shared}:{deliveries:Delivery[],run:Run,shared:(id:string,status:boolean)=>void}) {
  const [secret,setSecret]=useState<{id:string,config:string}>()
  const [pairing,setPairing]=useState('')
  const [copied,setCopied]=useState(false)
  function share(d:Delivery){
    run('更新授权',async()=>{
      const path=`deliveries/${d.id}/share`
      if(d.shared){
        await api(path,'DELETE')
        if(secret?.id===d.id)setSecret(undefined)
      }else{
        const {config}=await api<{config:object}>(path,'POST')
        setCopied(false);setSecret({id:d.id,config:JSON.stringify(config,null,2)})
      }
      shared(d.id,!d.shared)
    })
  }
  return <div className="stack">
    {!deliveries.length && <p>还没有交付记录。先在复核或 Graph 中冻结一个出口。</p>}
    {deliveries.map(d=><section className="package stack" key={d.id}>
      <div className="line"><b className={`badge ${d.lane}`}>{d.lane}</b><strong className="grow">{d.name} · v{d.rev}</strong>
        <span>{d.ready}/{d.total} · {d.media?'含预览':'纯文本'}</span></div>
      <small>SHA-256 · {d.sha256}</small>
      <div className="line wrap">
        <button onClick={()=>run('下载中',()=>download(`deliveries/${d.id}/zip`,`${d.name}-${d.lane}-v${d.rev}.zip`))}><Download/>下载 ZIP</button>
        <button onClick={()=>setPairing(pairing===d.id?'':d.id)}>原件配对</button>
        <button onClick={()=>share(d)}>{d.shared?<><Unplug/>撤销授权</>:<><KeyRound/>授权 MCP</>}</button>
      </div>
      {pairing===d.id && <label>选择全部对应原件，核对名称和 SHA-256 后下载 train.jsonl
        <input type="file" multiple accept="image/*" onChange={e=>{
          const files=Array.from(e.target.files??[]);e.target.value=''
          if(files.length)run('核对原件',()=>download(`deliveries/${d.id}/pair`,'train.jsonl',upload(files)))
        }}/></label>}
      {d.shared && secret?.id===d.id && <>
        <div className="warning">凭据仅展示一次。持有者可领取此包，撤权不会收回已下载副本。</div>
        <textarea aria-label="MCP 配置" readOnly rows={7} value={secret.config} onFocus={e=>e.target.select()}/>
        <button onClick={()=>run('复制中',async()=>{await navigator.clipboard.writeText(secret.config);setCopied(true)})}><Copy/>{copied?'已复制':'复制配置'}</button>
      </>}
    </section>)}
  </div>
}
