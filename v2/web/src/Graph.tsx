import { useLayoutEffect, useRef, useState } from 'react'
import { ArrowLeft, ChevronLeft, ChevronRight, Columns2, Download, Funnel, Image, Maximize, Minus, Plus, SlidersHorizontal } from 'lucide-react'
import { imageURL, lanes, type Item, type Lane, type Row, type Task } from './api'
import './graph.css'

interface GraphProps {
  task: Task
  focus: string
  previous?: Task
  onFocus: (id: string) => void
  onSettings: (lane: Lane) => void
  onReview: () => void
  onFreeze: (lane: Lane) => void
  onBack: () => void
}

type Step = 'source' | 'process' | 'output'
const labels = {entity: '实体标签', image: '整图描述'}
const actions = {entity: '提取标签', image: '提取描述'}
const states = {ready: '可用', missing: '缺标注', review: '待复核', excluded: '已排除'}
const kinds = {image: '整图', entity: '实体', relation: '关系', composition: '组合'}

function Sample({item, boxes}: {item: Item, boxes: boolean}) {
  const ratio = item.width / item.height
  return <div className="gr-picture" style={{width: `min(100%, ${32 * ratio}dvh)`, aspectRatio: ratio}}>
    <img src={imageURL(item)} alt={item.name} draggable={false}/>
    {boxes && item.annotations.map(({bbox, text, kind}, i) => {
      if (!bbox || kind !== 'entity') return null
      const [l,t,r,b] = bbox
      return <span key={i} className="gr-box" title={text}
        style={{left: `${l*100}%`, top: `${t*100}%`, width: `${(r-l)*100}%`, height: `${(b-t)*100}%`}}>
        <b className="truncate">{text}</b>
      </span>
    })}
  </div>
}

function RowPreview({row, tags}: {row?: Row, tags: boolean}) {
  if (!row) return <small>此素材不在选区内</small>
  return <div className="gr-result">
    <div className="gr-state"><b className={row.status === 'ready' ? 'gr-ready' : ''}>{states[row.status]}{row.rank != null && ` #${row.rank}`}</b> · {row.reason}</div>
    {row.text && (tags ? <div className="gr-tags">{row.text.split(', ').map((tag,i) => <span key={i}>{tag}</span>)}</div>
      : <p>{row.text}</p>)}
  </div>
}

export function Graph({task, focus, previous, onFocus, onSettings, onReview, onFreeze, onBack}: GraphProps) {
  const [step, setStep] = useState<Step>('process')
  const [lane, setLane] = useState<Lane>('A')
  const [fit, setFit] = useState(112)
  const [manual, setManual] = useState<number>()
  const viewport = useRef<HTMLDivElement>(null)
  const thumb = useRef<HTMLButtonElement>(null)
  const zoom = manual ?? fit
  const minZoom = Math.min(60, fit)
  const source = step === 'source'
  const {items, config, results} = task
  const index = Math.max(0, items.findIndex(x => x.id === focus))
  const item = items[index]
  const selected = new Set(results.A.rows.map(r => r.id))
  const count = items.reduce((sum, x) => sum + (selected.has(x.id) ? x.annotations.length : 0), 0)
  const result = results[lane]
  const kind = config[lane].kind
  const row = result.rows.find(r => r.id === item?.id)
  const old = previous?.results[lane].rows.find(r => r.id === item?.id)
  const changed = old?.status !== row?.status || old?.text !== row?.text || old?.rank !== row?.rank || old?.reason !== row?.reason
  const title = source ? '素材' : step === 'process' ? actions[kind] : `输出 · ${lane} · ${labels[kind]}`

  useLayoutEffect(() => {
    const observer = new ResizeObserver(([{contentRect: {width, height}}]) => {
      setFit(Math.max(40, Math.floor(100 * Math.min(1.12, width / 608, height / 240))))
    })
    observer.observe(viewport.current!)
    return () => observer.disconnect()
  }, [])
  useLayoutEffect(() => {
    const el = viewport.current!
    el.scrollLeft = (el.scrollWidth - el.clientWidth) / 2
    el.scrollTop = (el.scrollHeight - el.clientHeight) / 2
  }, [zoom])
  useLayoutEffect(() => {
    const button = thumb.current
    if (button) {
      const strip = button.parentElement!
      strip.scrollLeft = button.offsetLeft - (strip.clientWidth - button.offsetWidth) / 2
    }
  }, [focus, task.id, step, lane])

  return <section className="gr-view" aria-label="Graph">
    <div className="gr-work">
      <div className="line gr-toolbar">
        <button className="icon" aria-label="返回工作台" title="返回工作台" onClick={onBack}><ArrowLeft/></button>
        <span className="truncate" title={task.name}>{task.name}</span><span>/ {items.length} 项</span>
        <span className="grow"/>
        <button className="quiet" onClick={onReview}><Columns2/>查看结果</button>
        <button className="icon" aria-label="适应画布" title="适应画布" onClick={() => setManual(undefined)}><Maximize/></button>
      </div>
      <div className="gr-viewport" ref={viewport}>
        <div className="gr-map" style={{width: 608 * zoom / 100, height: Math.max(204, 240 * zoom / 100)}}>
          <svg className="gr-wires" aria-hidden="true" viewBox="0 0 608 240" preserveAspectRatio="none">
            <path d="M176 120H196"/>
            {lanes.map(l => {
              const y = l === 'A' ? 51 : 189
              return <path key={l} className={!source && lane !== l ? 'gr-dim' : ''} d={`M196 120V${y}H216M392 ${y}H432`}/>
            })}
          </svg>
          <button className="gr-node gr-input" aria-pressed={source} onClick={() => setStep('source')}>
            <strong><Image/>素材</strong>
            <span className="truncate"><span className="gr-wide">{task.name} · </span>{selected.size} 项</span>
            <small className="truncate">{count} 条标注</small>
          </button>
          {lanes.map(l => {
            const {ready, total, shortage, steps} = results[l]
            const s = config[l]
            const note = s.query ? `检索「${s.query}」` : s.exclude ? `排除「${s.exclude}」` : steps.at(-1)
            return <div key={l} className={`gr-branch ${!source && lane !== l ? 'gr-dim' : ''}`} style={{gridRow: l === 'A' ? 1 : 3}}>
              <button className="gr-node gr-process" aria-pressed={lane === l && step === 'process'} aria-label={`${l} · ${actions[s.kind]}`}
                onClick={() => {setLane(l); setStep('process')}}>
                <strong><Funnel/>{actions[s.kind]}</strong>
                <span>{labels[s.kind]}</span>
                <small className="truncate" title={note}>{note}</small>
              </button>
              <button className="gr-node gr-output" aria-pressed={lane === l && step === 'output'} aria-label={`输出 · ${l} · ${labels[s.kind]}`}
                onClick={() => {setLane(l); setStep('output')}}>
                <strong><Download/>输出 · {l}<span className="gr-wide"> · {labels[s.kind]}</span></strong>
                <span className="gr-wide">预览结果</span><span className="gr-compact">{labels[s.kind]}</span>
                <small className="truncate">可用 {ready}/{total}{shortage > 0 && ` · 缺 ${shortage}`}</small>
              </button>
            </div>
          })}
        </div>
      </div>
      <div className="gr-controls">
        <div className="line">
          <button className="icon" disabled={zoom <= minZoom} aria-label="缩小" onClick={() => setManual(Math.max(minZoom, zoom-10))}><Minus/></button>
          <span>{zoom}%</span>
          <button className="icon" disabled={zoom >= 180} aria-label="放大" onClick={() => setManual(Math.min(180, zoom+10))}><Plus/></button>
        </div>
        {source ? <button className="quiet" onClick={onBack}>调整选区</button>
          : <button className="quiet" onClick={() => onSettings(lane)}>改这一步</button>}
        <span>{selected.size} 项 · {lanes.length} 个输出</span>
      </div>
    </div>
    <aside className="gr-side" aria-label="当前步骤">
      <div className="gr-scroll" key={`${step}-${lane}`}>
        <div className="line spread"><small>当前步骤</small>
          {!source && <button className="quiet" onClick={() => onSettings(lane)}><SlidersHorizontal/>{lane} 参数</button>}
        </div>
        <h2>{title}</h2>
        <div className="gr-sub">{source ? results.A.steps[0] : step === 'process' ? labels[kind]
          : `可用 ${result.ready}/${result.total}${result.shortage ? ` · 距目标还差 ${result.shortage} 张` : ''}`}</div>
        {item && <>
          <Sample item={item} boxes={source || kind === 'entity'}/>
          <div className="line gr-name">
            <strong className="grow truncate" title={item.name}>{item.name}</strong>
            <button className="icon" aria-label="上一张" disabled={!index} onClick={() => onFocus(items[index-1].id)}><ChevronLeft/></button>
            <small>{index+1}/{items.length}</small>
            <button className="icon" aria-label="下一张" disabled={index === items.length-1} onClick={() => onFocus(items[index+1].id)}><ChevronRight/></button>
          </div>
          <small>{item.annotations.length} 条标注{!selected.has(item.id) && ' · 未选择'}</small>
          <div className="gr-strip">
            {items.map(x => <button key={x.id} title={x.name} aria-label={`查看 ${x.name}`} aria-pressed={item.id === x.id}
              ref={item.id === x.id ? thumb : null} onClick={() => onFocus(x.id)}>
              <img src={imageURL(x)} alt="" loading="lazy" draggable={false}/>
            </button>)}
          </div>
          {source ? <div className="gr-annotations">
            {!item.annotations.length && <small>暂无标注内容</small>}
            {item.annotations.map((a,i) => <p key={i}><small>{kinds[a.kind]}</small>{a.text}</p>)}
          </div> : <>
            <RowPreview row={row} tags={kind === 'entity' && config.edits[item.id]?.[lane] === undefined}/>
            {previous && changed && <div className="gr-old"><small>上次 · v{previous.rev}</small><RowPreview row={old} tags={false}/></div>}
          </>}
        </>}
        {!source && <div className="gr-steps"><strong>{lane} · 处理步骤</strong>
          <ol>{result.steps.map((text,i) => <li key={i}>{text}</li>)}</ol>
        </div>}
      </div>
      <div className="gr-export">{source ? <button onClick={onReview}><Columns2/>查看结果</button>
        : <button onClick={() => onFreeze(lane)}><Download/>导出 · {lane} · {labels[kind]}</button>}</div>
    </aside>
  </section>
}
