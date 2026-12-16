import {useEffect, useState} from 'react'
import {api, type Library, type Run} from './api'

type Event = {name:string,rev:number,action:string,details:string,created_at:string}
export function Usage({library}:{library:Library}) {
  const [events,set] = useState<Event[]>([])
  const [error,fail] = useState('')
  useEffect(()=>{api<Event[]>('activity').then(set).catch(e=>fail(e.message))},[])
  return <div className="stack"><strong>GBC 批请求 {library.calls.vision} 次　·　模型请求 {library.calls.plans} 次</strong>
    <small>本机累计尝试数，含失败与超时。缓存复用不计入新请求，非金额。</small>
    {error && <p role="alert">{error}</p>}
    {!events.length && !error && <p>暂无使用明细。</p>}
    {events.map((e,i)=><div key={i} className="event"><div className="line spread"><strong>{e.action}</strong><small>{new Date(e.created_at+'Z').toLocaleString()}</small></div>
      <div>{e.details}</div><small>{e.name} · v{e.rev}</small></div>)}
  </div>
}
export function Settings({library,save,run}:{library:Library,save:(state:Library)=>void,run:Run}) {
  const [mode,set] = useState('')
  return <form className="stack" autoComplete="off" onSubmit={e=>{
    e.preventDefault();const data=Object.fromEntries(new FormData(e.currentTarget))
    run('保存连接',async()=>save(await api<Library>('settings','POST',{...data,mode,route:library.route})))
  }}>
    <div className="event"><b>本机视觉 · GBC</b><p>{library.gbc?'已配置 · 127.0.0.1:8793':'未启用 · 使用 vision.cmd 启动本机模型'}</p></div>
    <div><b>规划模型</b><p>{library.model || '未配置，当前可用本地规则'}</p></div>
    <select aria-label="切换规划连接" value={mode} onChange={e=>set(e.target.value)}>
      <option value="">选择连接方式…</option><option value="startup">恢复启动配置{library.startup?' · '+library.startup:''}</option>
      <option value="custom">自定义 OpenAI 兼容连接</option><option value="off">仅使用本地规则</option>
    </select>
    {mode==='custom' && <><label>API 根地址<input required type="url" name="base" placeholder="http://127.0.0.1:8792/v1"/></label>
      <label>模型名<input required name="name" placeholder="LiquidAI/LFM3-VL-2B"/></label>
      <label>API 密钥<input type="password" name="key" autoComplete="new-password" placeholder="本地无鉴权可留空"/></label></>}
    <small>连接仅在本次运行生效，不写入数据库。保存不发送请求。使用模型前请在对话中确认发送范围。</small>
    <button className="primary" disabled={!mode}>保存连接</button>
  </form>
}