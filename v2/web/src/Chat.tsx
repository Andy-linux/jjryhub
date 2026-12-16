import {useEffect, useRef, useState} from 'react'
import {ArrowUp, ArrowUpRight, ChevronRight, Images, Plus, ScanLine, Workflow} from 'lucide-react'
import {imageURL, lanes, type Task, type Library} from './api'
import {Album} from './Darkroom'
import {Summary} from './Results'

export function Chat({task,library,ask,decide,review,open,add,gallery,graph,text,setText}: {
  task:Task,library:Library,ask:(args:object,clear:()=>void)=>void,decide:(accept:boolean)=>void,
  review:(id:string)=>void,open:(id:string)=>void,add:()=>void,gallery:()=>void,graph:()=>void,
  text:string,setText:(text:string)=>void
}) {
  const [useModel,enable]=useState(false)
  const [samples,allow]=useState(false)
  const model=useModel && !!library.model
  const input=useRef<HTMLTextAreaElement>(null)
  const end=useRef<HTMLDivElement>(null)
  const shots=task.items.filter(i=>task.config.selection===null||task.config.selection.includes(i.id))
  const {messages,proposal}=task
  const ideas=[['选片','第二套只取两张'],['整理','第一套实体标签，第二套整图描述'],['核对',model?'先查当前结果，第二套哪些图没入选，为什么？':'检查缺标']]
  useEffect(()=>{if(messages.length)end.current?.scrollIntoView({block:'end'})},[messages])
  const strip=<div className="strip">{shots.slice(0,5).map(i=><button key={i.id} onClick={()=>review(i.id)} title={i.name}><img alt={i.name} src={imageURL(i)}/></button>)}</div>
  return <section className="talk">
    <div className="talk-bar line spread"><Album task={task} library={library} open={open}/><button className="quiet" onClick={add}><Plus/>导入素材</button></div>
    <div className="conversation"><div className={'thread '+(!messages.length?'opening':'')}>
      {!messages.length ? <>{strip}<h1>这批素材，想怎么用<span>？</span></h1>
        <p>{shots.length?'点图查看标注，或说出你想要的选片和整理方式。':'还没有选择素材，请先在图库勾选。'}</p>
        <div className="line hero-actions"><button className="primary" disabled={!shots.length} onClick={()=>review(shots[0].id)}><Images/>查看样片</button><button onClick={gallery}>挑素材</button></div>
      </> : <div className="turns" role="log">
        {messages.map((m,i)=><article key={i} className={m.role}><small>{m.role==='user'?'你':'暗房助手'}</small><p>{m.text}</p></article>)}
        {task.trace?.length ? <div className="trace">{task.trace.map((s,i)=><div key={i}><ScanLine/>{s}</div>)}</div>:null}
        {proposal ? <div className="proposal stack"><strong>待确认的模型提案</strong><Summary task={{...task,...proposal}} previous={task}/>
          <div className="line"><button className="primary" onClick={()=>decide(true)}>应用提案</button><button onClick={()=>decide(false)}>放弃</button><small>未应用前不会改变结果</small></div></div> : <>
          <div className="turn-summary">{lanes.map(l=><span key={l}>{l} · {task.results[l].ready}/{shots.length} 可用</span>)}<small>当前版本 v{task.rev}</small></div>
          {strip}<div className="line"><button className="primary" disabled={!shots.length} onClick={()=>review(shots[0].id)}>看样片与差异<ChevronRight/></button><button onClick={graph}><Workflow/>打开 Graph</button></div></>}
        <div ref={end}/>
      </div>}
    </div></div>
    {!proposal && <div className="writer-wrap"><form className="writer" onSubmit={e=>{
      e.preventDefault();if(!text.trim()||!shots.length)return
      ask({text:text.trim(),model,samples:model&&samples,route:library.route},()=>{setText('');allow(false)})
    }}>
      <textarea ref={input} rows={messages.length?2:3} aria-label="助手指令" value={text} maxLength={800} onChange={e=>setText(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();e.currentTarget.form?.requestSubmit()}}} placeholder={messages.length?'补充要求，例如：第二套每帖最多一张…':'说说打算用在哪里，或想找什么样的画面…'}/>
      <div className="line"><button type="button" className="scope" onClick={gallery}><Images/>选区 · {shots.length} 张</button><div className="grow"/>
        {library.model?<label className="line"><input type="checkbox" checked={model} onChange={e=>{enable(e.target.checked);allow(false)}}/>使用模型</label>:<small>本地规则</small>}
        <button type="submit" className="primary send" disabled={!text.trim()||!shots.length} aria-label={model?'发送到模型':'发送'}><ArrowUp/></button></div>
    </form>
    <div className="disclosure">{model?<>{library.model} · 发送指令和选区统计，不发图片。<label className="line"><input type="checkbox" checked={samples} onChange={e=>allow(e.target.checked)}/>本次允许查样（前 3 张各 4 条，每条最多 80 字）</label></>:'本地规则直接应用，未调用模型。A 为第一套，B 为第二套。'}</div>
    {!messages.length && <div className="ideas">{ideas.map(([label,q])=><button key={label} onClick={()=>{setText(q);input.current?.focus()}}><span className="line spread">{label}<ArrowUpRight/></span>{q}</button>)}</div>}
    </div>}
  </section>
}