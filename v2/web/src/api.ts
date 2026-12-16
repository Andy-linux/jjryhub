export const lanes = ['A', 'B'] as const
export type Lane = typeof lanes[number]
export interface Annotation {
  kind: 'entity' | 'image' | 'relation' | 'composition'
  text: string
  vertex: string
  bbox: [number, number, number, number] | null
  links: {target: string, text: string}[]
}
export interface Item {
  id: string
  name: string
  sha: string
  width: number
  height: number
  post_id: string
  author_id: string
  annotations: Annotation[]
  state: 'missing' | 'imported' | 'gbc' | 'failed' | 'unknown' | 'running'
  error: string
  starred: boolean
  pending_key?: string
  reused?: boolean
}
export interface Settings {
  kind: 'entity' | 'image'
  exclude: string
  query: string
  exact: boolean
  take: number
  group: 'post_id' | 'author_id' | ''
  per_group: number
  per_image: number
  dedupe: boolean
  sort: 'input' | 'name'
}
export type Config = Record<Lane, Settings> & {
  selection: string[] | null
  edits: Record<string, Partial<Record<Lane, string>>>
}
export interface Row {
  id: string
  status: 'ready' | 'excluded' | 'missing' | 'review'
  reason: string
  text: string
  rank: number | null
}
export interface Result {
  total: number
  ready: number
  shortage: number
  rows: Row[]
  steps: string[]
}
export interface Task {
  id: string
  name: string
  rev: number
  items: Item[]
  config: Config
  results: Record<Lane, Result>
  proposal?: {config: Config, results: Record<Lane, Result>, summary: string} | null
  messages: {role: 'user' | 'assistant', text: string}[]
  trace?: string[]
  previous?: Pick<Task, 'rev'|'config'|'results'>
  batch?: {rev:number,total:number,generated:number,reused:number,waiting:number,failed:number}
}
export interface Delivery {
  id: string
  name: string
  lane: Lane
  rev: number
  ready: number
  total: number
  sha256: string
  shared: boolean
  task_id: string
  media: boolean
}
export interface Library {
  tasks: {id: string, name: string, rev: number, count: number, cover?: string}[]
  route: string
  startup: string
  deliveries: Delivery[]
  gbc: boolean
  model: string
  calls: {vision: number, plans: number}
}

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {super(message)}
}

async function request(path: string, method: string, data?: FormData | object) {
  const headers = new Headers()
  if (method !== 'GET') headers.set('X-JJRY', '1')
  let body: BodyInit | undefined
  if (data instanceof FormData) body = data
  else if (data) {
    headers.set('Content-Type', 'application/json')
    body = JSON.stringify(data)
  }
  const response = await fetch(`/api/${path}`, {method, headers, body, cache: 'no-store'})
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new ApiError(response.status, typeof error?.detail === 'string' ? error.detail : `操作失败（${response.status}）`)
  }
  return response
}

export async function api<T>(path: string, method = 'GET', data?: FormData | object): Promise<T> {
  return (await request(path, method, data)).json()
}
export function taskAction<T = Task>(task: Task, action: string, data: object) {
  return api<T>(`tasks/${task.id}/${action}`, 'POST', {rev: task.rev, ...data})
}
export function upload(files: File[]) {
  const data = new FormData()
  for (const file of files) data.append('files', file)
  return data
}
export async function download(path: string, filename: string, data?: FormData) {
  const response = await request(path, data ? 'POST' : 'GET', data)
  const a = document.createElement('a')
  a.href = URL.createObjectURL(await response.blob())
  a.download = filename
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 30000)
}
export const imageURL = (item: Item) => `/api/images/${item.id}`
export type Run = (label: string, action: () => Promise<void>) => void
