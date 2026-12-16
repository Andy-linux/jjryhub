import { useState } from 'react'
import { Check, ListChecks, RotateCcw, SlidersHorizontal } from 'lucide-react'
import { lanes, type Task, type Settings, type Lane, type Row } from './api'

const labels = {entity: '实体标签', image: '整图描述'}
const status = {ready: '可用', excluded: '已排除', missing: '缺标注', review: '待复核'}
const fields: Record<keyof Settings, string> = {
  kind: '输出类型', query: '标注检索', exclude: '排除词', exact: '精确匹配', take: '总数上限',
  group: '分组依据', per_group: '每组上限', per_image: '单图上限', dedupe: '图片去重', sort: '排序'
}
const values: Record<string,string> = {...labels, post_id: '帖子', author_id: '作者', input: '导入顺序', name: '文件名', true: '是', false: '否'}
const keys = Object.keys(fields) as (keyof Settings)[]
function changes(before: Settings, after: Settings) {
  return keys.filter(k => before[k] !== after[k]).map(k => {
    const show = (s: Settings) => ['query','exclude'].includes(k) ? s[k] : values[String(s[k])] ?? s[k]
    return <div className="diff" key={k}><span>{fields[k]}</span><span>{show(before) || '—'}</span>→<b>{show(after) || '—'}</b></div>
  })
}

export function Parameters({initial, apply}: {initial: Settings, apply: (s: Settings) => void}) {
  const [s, set] = useState(initial)
  const diff = changes(initial, s)
  function field(k: 'query'|'exclude'|'take'|'per_group'|'per_image', placeholder?: string) {
    const numeric = typeof s[k] === 'number'
    return <label>{fields[k]}<input type={numeric ? 'number' : 'text'} min={k === 'per_group' ? 1 : 0}
      disabled={k === 'per_group' && !s.group} placeholder={placeholder} defaultValue={initial[k]} required={numeric}
      onChange={e => set({...s, [k]: numeric ? e.target.valueAsNumber : e.target.value})}/></label>
  }
  return <form className="stack" onSubmit={e => {e.preventDefault(); apply(s)}}>
    <div className="pair">
      <label>输出类型<select value={s.kind} onChange={e => set({...s, kind: e.target.value as Settings['kind']})}>
        <option value="entity">实体标签</option><option value="image">整图描述</option></select></label>
      <label>排序<select value={s.sort} onChange={e => set({...s, sort: e.target.value as Settings['sort']})}>
        <option value="input">导入顺序</option><option value="name">文件名</option></select></label>
      {field('query','搜索所有标注')}{field('exclude','留空不排除')}
      <label className="line"><input type="checkbox" checked={s.exact} onChange={e => set({...s, exact: e.target.checked})}/>精确匹配</label>
      <label className="line"><input type="checkbox" checked={s.dedupe} onChange={e => set({...s, dedupe: e.target.checked})}/>图片去重</label>
      <label>分组依据<select value={s.group} onChange={e => set({...s, group: e.target.value as Settings['group']})}>
        <option value="">不分组</option><option value="post_id">帖子</option><option value="author_id">作者</option></select></label>
      {field('per_group')}{field('take')}{field('per_image')}
    </div>
    <small>总数与单图上限填 0 表示不限。仅调整本出口，已改写的文本优先。</small>
    {!!diff.length && <div className="summary">{diff}</div>}
    <button className="primary" disabled={!diff.length}>应用并重算</button>
  </form>
}

function State({row}: {row?: Row}) {
  return <span className={`state ${row?.status || ''}`}>{row ? status[row.status] : '未选择'}{row?.rank != null && ` #${row.rank}`}</span>
}

function result(task: Task, lane: Lane, id: string) {
  return task.results[lane].rows.find(x => x.id === id)
}
export type Drafts = Record<string, Partial<Record<Lane, string>>>
export function Results({task, id, draft, update, restore, settings, list, previous}: {
  task: Task, id: string, draft?: Drafts[string], update: (lane: Lane, text?: string) => void,
  restore: (lane: Lane) => void, settings: (lane: Lane) => void, list: () => void, previous?: Task
}) {
  return <section className="outputs">
    <div className="line"><h2 className="grow">图文校对</h2>
      <button className="quiet" onClick={list}><ListChecks/>结果清单</button>
    </div>
    {lanes.map(lane => {
      const row = result(task,lane,id)
      const s = task.config[lane]
      const {ready,total,shortage} = task.results[lane]
      const old = previous?.results[lane]
      const changed = previous && changes(previous.config[lane],s).length > 0
      const edited = task.config.edits[id]?.[lane] !== undefined
      const dirty = draft?.[lane] !== undefined
      return <section key={lane} className="output panel">
        <div className="line"><b className={`badge ${lane}`}>{lane}</b><h2 className="grow">{labels[s.kind]}</h2>
          <button aria-label={`${lane} 参数`} onClick={() => settings(lane)}><SlidersHorizontal/>参数</button></div>
        <div className="summary-line line"><strong>{old && old.ready !== ready && `${old.ready} → `}{ready} / {total} 可用</strong>
          {shortage > 0 && <span className="missing">缺 {shortage}</span>}
        </div>
        <div className="line"><State row={row}/><small className="grow">{dirty ? '草稿' : edited ? '已改写' : ''}</small>
          {dirty ? <button className="quiet" onClick={() => update(lane)}><RotateCcw/>撤回</button>
            : edited && <button className="quiet" onClick={() => restore(lane)}><RotateCcw/>还原</button>}
        </div>
        {row && ['ready','missing'].includes(row.status) ? <textarea rows={2} key={id} aria-label={`${lane} 文本`} placeholder={row.status === 'missing' ? `${row.reason} · 可手动填写` : ''} value={draft?.[lane] ?? row.text}
          onChange={e => update(lane, e.target.value === row.text ? undefined : e.target.value)}/>
          : <div className="empty-text">{row ? row.reason : '勾选此素材后查看结果'}</div>}
        <div className="line rule"><span className="truncate grow" title={row?.reason}>{row?.status === 'ready' && row.reason || (s.take ? `最多 ${s.take} 张` : '总数不限')}</span>
          {changed ? <button className="change" onClick={list}>查看变化</button> : <span>仅改本图 · {lane}</span>}</div>
      </section>
    })}
  </section>
}

export function Summary({task, previous, jump}: {task: Task, previous?: Task, jump?: (id: string) => void}) {
  return <div className="stack">
    <div className="compare">{lanes.map(lane => {
      const r = task.results[lane]
      const old = previous?.results[lane]
      return <section key={lane}><div className="line"><b className={`badge ${lane}`}>{lane}</b><strong>{labels[task.config[lane].kind]}</strong></div>
        <p>{previous && old && `v${previous.rev} · ${old.ready}/${old.total} → `}{r.ready}/{r.total} 可用{r.shortage > 0 && ` · 缺 ${r.shortage}`}</p>
        {previous && changes(previous.config[lane],task.config[lane])}
        {!jump && <ol>{r.steps.map((x,i) => <li key={i}>{x}</li>)}</ol>}
      </section>
    })}</div>
    {jump && task.items.map(item => {
      if (!lanes.some(l => result(task,l,item.id) || previous && result(previous,l,item.id))) return null
      return <section className="list-row" key={item.id}>
        <button className="quiet" onClick={() => jump(item.id)}><Check/>{item.name}</button>
        <div className="compare">{lanes.map(l => {
          const row = result(task,l,item.id)
          const old = previous && result(previous,l,item.id)
          return <div key={l}><b>{l}</b> <State row={row}/>
            <div className="line-text">{row?.text}</div><small>{row?.reason}</small>
            {previous && JSON.stringify(old) !== JSON.stringify(row) && <div className="previous">上次 · <State row={old}/><div className="line-text">{old?.text || old?.reason}</div></div>}
          </div>
        })}</div>
      </section>
    })}
  </div>
}
