import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { AlertTriangle, Ban, Bot, CheckCircle2, Cpu, Database, EyeOff, FileText, Send, Sparkles, Square, UserRound, Wrench } from 'lucide-react'
import { ApiError, api, authFetch, errorMessage, uid, type Model, type Persona } from '../api'
import { useAuth } from '../auth'
import { useConversations, type Conversation } from '../conversations'
import Markdown from '../components/Markdown'
import { Alert, Badge, Card, Spinner, btnGhost, btnPrimary, cx } from '../components/ui'

type Step = {
  id: string
  tool: string
  args: Record<string, unknown>
  status: 'running' | 'done'
  rows?: number | null
  passages?: number
  error?: string | null
  masked?: boolean
}
type Source = { citation: string; doc: string; page: number; snippet?: string }
type Msg = {
  id: string
  role: 'user' | 'assistant'
  text: string
  steps: Step[]
  sources: Source[]
  streaming?: boolean
  error?: string
  persona?: string
  traceId?: string
  model?: string
  provider?: string
  gotDone?: boolean
}
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Ev = Record<string, any>

const DENIED = /denied|not allowed|not permitted|not available|forbidden|no access|not authori|outside your/i
const MASKED = /"masked"\s*:\s*(true|\[\s*")|\[MASKED\]|\*{3,}|REDACTED/i

const LS_PERSONA = 'brightline.persona'
const LS_MODEL = 'brightline.model'
const str = (v: unknown): string => (v == null ? '' : typeof v === 'string' ? v : JSON.stringify(v))
const PROVIDER_LABEL: Record<string, string> = { groq: 'Groq', gemini: 'Google Gemini' }

function lastRunning(steps: Step[], tool: string) {
  for (let i = steps.length - 1; i >= 0; i--) if (steps[i].tool === tool && steps[i].status === 'running') return i
  return -1
}

function applyEvent(m: Msg, ev: Ev): Msg {
  switch (ev.type) {
    case 'start':
      return { ...m, persona: ev.persona ?? m.persona, model: ev.model ?? m.model, provider: ev.provider ?? m.provider }
    case 'token':
      return { ...m, text: m.text + str(ev.text) }
    case 'step': {
      // tokens written before a step were a draft
      const args = ev.args && typeof ev.args === 'object' ? ev.args : {}
      return { ...m, text: '', steps: [...m.steps, { id: str(ev.id) || uid(), tool: str(ev.tool) || 'tool', args, status: 'running' }] }
    }
    case 'result': {
      const i = lastRunning(m.steps, ev.tool)
      if (i < 0) return m
      const steps = m.steps.slice()
      steps[i] = { ...steps[i], status: 'done', rows: ev.rows, passages: ev.passages, error: ev.error == null ? null : str(ev.error), masked: Boolean(ev.masked) || MASKED.test(JSON.stringify(ev)) }
      return { ...m, steps }
    }
    case 'done': {
      const doneSteps: unknown[] = Array.isArray(ev.steps) ? ev.steps : []
      const steps = m.steps.map((s, i) => (doneSteps[i] && MASKED.test(JSON.stringify(doneSteps[i])) ? { ...s, masked: true } : s))
      // An empty final answer must not wipe the streamed text (that showed up as a blank reply).
      const answer = typeof ev.answer === 'string' && ev.answer.trim() ? ev.answer : m.text
      const sources = Array.isArray(ev.sources) ? (ev.sources as Source[]).filter((s) => s && typeof s === 'object') : []
      const error = !answer.trim() && !m.error ? 'The agent returned an empty answer. Try rephrasing or pick another model.' : m.error
      return { ...m, text: answer, sources, traceId: ev.trace_id ? str(ev.trace_id) : undefined, steps, model: ev.model ?? m.model, provider: ev.provider ?? m.provider, gotDone: true, error }
    }
    case 'error':
      return { ...m, error: str(ev.message) || 'Agent error', gotDone: true }
    default:
      return m
  }
}

const toolIcon = (t: string) => (t === 'run_sql' || t.includes('table') ? Database : t.includes('doc') || t.includes('page') ? FileText : Wrench)

function argSummary(args: Record<string, unknown>) {
  const v = args.sql ?? args.query ?? args.table ?? args.doc
  const s = typeof v === 'string' ? v : JSON.stringify(args)
  return s.length > 160 ? s.slice(0, 160) + '...' : s
}

function Timeline({ steps }: { steps: Step[] }) {
  return (
    <ol className="relative space-y-2 border-l border-slate-200 pl-5">
      {steps.map((s) => {
        const Icon = toolIcon(s.tool)
        const denied = !!s.error && DENIED.test(s.error)
        return (
          <li key={s.id} className="relative">
            <span className={cx('absolute -left-[29px] top-1 grid h-4 w-4 place-items-center rounded-full ring-4 ring-slate-50', s.status === 'running' ? 'bg-indigo-100' : s.error ? 'bg-rose-100' : 'bg-emerald-100')}>
              {s.status === 'running' ? <Spinner className="h-3 w-3 text-indigo-600" /> : s.error ? <Ban className="h-3 w-3 text-rose-600" /> : <CheckCircle2 className="h-3 w-3 text-emerald-600" />}
            </span>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <Icon className="h-3.5 w-3.5 text-slate-500" />
              <span className="font-mono font-medium text-slate-800">{s.tool}</span>
              {s.status === 'running' && <span className="text-slate-400">running...</span>}
              {typeof s.rows === 'number' && <Badge tone="blue">{s.rows} rows</Badge>}
              {typeof s.passages === 'number' && <Badge tone="blue">{s.passages} passages</Badge>}
              {s.error && (
                <Badge tone={denied ? 'red' : 'amber'} title={s.error}>
                  {denied ? <Ban className="h-3 w-3" /> : <AlertTriangle className="h-3 w-3" />}
                  {denied ? 'Denied' : 'Error'}
                </Badge>
              )}
              {s.masked && (
                <Badge tone="amber">
                  <EyeOff className="h-3 w-3" />
                  Masked
                </Badge>
              )}
            </div>
            <div className="mt-0.5 truncate font-mono text-[11px] text-slate-500" title={JSON.stringify(s.args)}>
              {argSummary(s.args)}
            </div>
            {s.error && (
              <div className="mt-0.5 text-[11px] text-rose-600">
                {denied ? (
                  <>
                    You don't have access to this data. Ask an admin for a role that grants it.{' '}
                    <Link to="/access" className="font-medium underline">
                      See My access
                    </Link>
                  </>
                ) : (
                  s.error
                )}
              </div>
            )}
          </li>
        )
      })}
    </ol>
  )
}

async function openDoc(s: Source) {
  const w = window.open('', '_blank') // open before the await so popup blockers allow it
  const r = await authFetch(`/api/documents/${encodeURIComponent(s.doc)}/file`)
  if (!r.ok) {
    w?.close()
    alert('This document is not available to your role.')
    return
  }
  const url = URL.createObjectURL(await r.blob())
  if (w) w.location.href = `${url}#page=${s.page}`
}

function AssistantMessage({ m, personaName, modelName }: { m: Msg; personaName?: string; modelName?: string }) {
  return (
    <div className="flex gap-3">
      <div className="mt-1 grid h-8 w-8 shrink-0 place-items-center rounded-full bg-indigo-600 text-white">
        <Bot className="h-4 w-4" />
      </div>
      <Card className="min-w-0 flex-1 space-y-4 p-4">
        <div className="flex items-center gap-2 text-xs text-slate-500">
          <span className="font-medium text-slate-700">{personaName ?? 'Assistant'}</span>
          {m.streaming && <Spinner className="h-3 w-3" />}
          {m.traceId && <span className="font-mono">trace {m.traceId.slice(0, 8)}</span>}
        </div>
        {m.steps.length > 0 && (
          <div className="rounded-lg bg-slate-50 p-3">
            <div className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Steps</div>
            <Timeline steps={m.steps} />
          </div>
        )}
        {m.text ? <Markdown text={m.text} /> : m.streaming ? <div className="text-sm text-slate-400">Thinking...</div> : null}
        {m.error && <Alert>{m.error}</Alert>}
        {m.model && !m.streaming && (
          <div className="text-[11px] text-slate-400">
            Answered by <span className="font-medium text-slate-500">{modelName ?? m.model}</span>
            {m.provider && <> via {PROVIDER_LABEL[m.provider] ?? m.provider}</>}
          </div>
        )}
        {m.sources.length > 0 && (
          <div>
            <div className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Citations</div>
            <div className="grid gap-2 sm:grid-cols-2">
              {m.sources.map((s) => (
                <button key={s.citation} onClick={() => openDoc(s)} className="rounded-lg border border-slate-200 p-2.5 text-left transition hover:border-indigo-300 hover:bg-indigo-50/40">
                  <div className="flex items-center gap-1.5 text-xs font-medium text-slate-800">
                    <FileText className="h-3.5 w-3.5 shrink-0 text-indigo-600" />
                    <span className="truncate">{s.doc}</span>
                    <span className="shrink-0 text-slate-500">p.{s.page}</span>
                  </div>
                  {s.snippet && <div className="mt-1 line-clamp-2 text-[11px] text-slate-500">{s.snippet}</div>}
                </button>
              ))}
            </div>
          </div>
        )}
      </Card>
    </div>
  )
}

type StoredMsg = { id: number; role: 'user' | 'assistant'; content: string; meta: Ev; created_at: string }
type ConvDetail = Conversation & { messages: StoredMsg[] }

/** A stored message (GET /api/conversations/:id) as the Msg the page renders. */
function fromStored(m: StoredMsg): Msg {
  const meta = m.meta && typeof m.meta === 'object' ? m.meta : {}
  const steps: Step[] = (Array.isArray(meta.steps) ? meta.steps : []).map((s: Ev, i: number) => ({
    id: str(s.id) || `s${m.id}-${i}`,
    tool: str(s.tool) || 'tool',
    args: s.args && typeof s.args === 'object' ? s.args : {},
    status: 'done' as const,
    rows: s.rows,
    passages: s.passages,
    error: s.error == null ? null : str(s.error),
    masked: Boolean(s.masked) || MASKED.test(JSON.stringify(s)),
  }))
  const sources = Array.isArray(meta.sources) ? (meta.sources as Source[]).filter((s) => s && typeof s === 'object') : []
  // a stored error is shown only when there is no answer text (e.g. a failed or stopped turn)
  const error = !m.content.trim() && meta.error ? str(meta.error) : undefined
  return { id: `m${m.id}`, role: m.role, text: m.content, steps, sources, persona: meta.persona, model: meta.model, provider: meta.provider, traceId: meta.trace_id ? str(meta.trace_id) : undefined, error, gotDone: true }
}

export default function Chat() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const { id: routeId } = useParams()
  const locKey = useLocation().key // changes on every navigation, so "New chat" resets even when the URL is already /chat
  const { refresh } = useConversations()
  const [personas, setPersonas] = useState<Persona[]>([])
  const [persona, setPersonaState] = useState('')
  const [models, setModels] = useState<Model[]>([])
  const [model, setModelState] = useState('')
  const [messages, setMessages] = useState<Msg[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [loadErr, setLoadErr] = useState('')
  const [convLoading, setConvLoading] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const modelsRef = useRef<Model[]>([])
  // set when this page itself moved the URL to a just-created conversation: do not reload it mid-stream
  const ownNavRef = useRef<string | null>(null)

  useEffect(() => {
    api<Persona[]>('/api/personas')
      .then((all) => {
        const allowed = all.filter((p) => user?.personas.includes(p.id))
        setPersonas(allowed)
        const saved = localStorage.getItem(LS_PERSONA)
        setPersonaState((cur) =>
          allowed.some((p) => p.id === cur) ? cur : allowed.some((p) => p.id === saved) ? saved! : (allowed.find((p) => p.id === 'generalist') ?? allowed[0])?.id || '',
        )
      })
      .catch((e) => setLoadErr((e as Error).message))
    api<Model[]>('/api/models')
      .then((list) => {
        const ms = Array.isArray(list) ? list : []
        modelsRef.current = ms
        setModels(ms)
        const saved = localStorage.getItem(LS_MODEL)
        setModelState((cur) => (ms.some((x) => x.id === cur) ? cur : ms.some((x) => x.id === saved) ? saved! : ms[0]?.id || ''))
      })
      .catch((e) => setLoadErr(`Could not load models: ${(e as Error).message}`))
  }, [user])

  // Load the selected conversation (or reset to a new chat). Returns only a cleanup function.
  useEffect(() => {
    if (routeId && routeId === ownNavRef.current) return // our own navigation after the first answer started
    ownNavRef.current = null
    abortRef.current?.abort()
    abortRef.current = null
    setBusy(false)
    setInput('')
    setLoadErr('')
    if (!routeId) {
      setMessages([])
      const sp = localStorage.getItem(LS_PERSONA)
      const sm = localStorage.getItem(LS_MODEL)
      if (sp && user?.personas.includes(sp)) setPersonaState(sp)
      if (sm && (!modelsRef.current.length || modelsRef.current.some((x) => x.id === sm))) setModelState(sm)
      return
    }
    let cancelled = false
    setMessages([])
    setConvLoading(true)
    api<ConvDetail>(`/api/conversations/${routeId}`)
      .then((c) => {
        if (cancelled) return
        setMessages((c.messages ?? []).map(fromStored))
        if (c.persona && user?.personas.includes(c.persona)) setPersonaState(c.persona)
        const ms = modelsRef.current
        if (c.model && (!ms.length || ms.some((x) => x.id === c.model))) setModelState(c.model)
      })
      .catch((e) => {
        if (cancelled) return
        if (e instanceof ApiError && e.status === 404) navigate('/chat', { replace: true })
        else setLoadErr(`Could not load this conversation: ${(e as Error).message}`)
      })
      .finally(() => {
        if (!cancelled) setConvLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [routeId, locKey]) // eslint-disable-line react-hooks/exhaustive-deps

  // the choice also becomes the default for new chats; the conversation stores it on the next send
  function setPersona(id: string) {
    setPersonaState(id)
    localStorage.setItem(LS_PERSONA, id)
  }
  function setModel(id: string) {
    setModelState(id)
    localStorage.setItem(LS_MODEL, id)
  }
  const modelName = (id?: string) => models.find((x) => x.id === id)?.label ?? id
  const providers = [...new Set(models.map((x) => x.provider))]

  // Braces matter: newer browsers make scrollIntoView return a Promise, and an effect
  // must return nothing or a cleanup function ("destroy is not a function" otherwise).
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages])

  const nameOf = (id?: string) => personas.find((p) => p.id === id)?.name ?? id

  async function send() {
    const q = input.trim()
    if (!q || busy || !persona) return
    const aid = uid()
    setMessages((ms) => [
      ...ms,
      { id: uid(), role: 'user', text: q, steps: [], sources: [] },
      { id: aid, role: 'assistant', text: '', steps: [], sources: [], streaming: true, persona },
    ])
    setInput('')
    setBusy(true)
    const patch = (fn: (m: Msg) => Msg) => setMessages((ms) => ms.map((m) => (m.id === aid ? fn(m) : m)))
    const ctrl = new AbortController()
    abortRef.current = ctrl
    try {
      const r = await authFetch('/agent/stream', {
        method: 'POST',
        body: JSON.stringify({ question: q, persona, ...(routeId ? { conversation_id: routeId } : {}), ...(model ? { model } : {}) }),
        signal: ctrl.signal,
      })
      if (!r.ok || !r.body) {
        const text = await r.text().catch(() => '')
        let data: unknown = null
        try {
          data = JSON.parse(text)
        } catch {
          /* not JSON */
        }
        throw new Error(`${errorMessage(data, text.slice(0, 300) || r.statusText || 'Request failed')} (HTTP ${r.status})`)
      }
      if (!(r.headers.get('content-type') ?? '').includes('text/event-stream')) {
        // e.g. a JSON error body: show it instead of parsing nothing and rendering a blank reply
        const data = await r.json().catch(() => null)
        throw new Error(errorMessage(data, 'The server did not return an answer stream.'))
      }
      const reader = r.body.getReader()
      const dec = new TextDecoder()
      let buf = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        buf = (buf + dec.decode(value, { stream: true })).replace(/\r\n/g, '\n')
        let i: number
        while ((i = buf.indexOf('\n\n')) >= 0) {
          const chunk = buf.slice(0, i)
          buf = buf.slice(i + 2)
          const data = chunk
            .split('\n')
            .filter((l) => l.startsWith('data:'))
            .map((l) => l.slice(5).trimStart())
            .join('\n')
          if (!data) continue
          let ev: Ev
          try {
            ev = JSON.parse(data)
          } catch {
            continue
          }
          if (!ev || typeof ev !== 'object') continue
          if (ev.type === 'start' && ev.conversation_id) {
            const cid = str(ev.conversation_id)
            if (cid !== routeId) {
              ownNavRef.current = cid // a new conversation: put it in the URL without reloading the page state
              navigate(`/chat/${cid}`, { replace: true })
            }
            refresh() // the new title shows up / moves to the top of the sidebar
          }
          patch((m) => applyEvent(m, ev))
        }
      }
      patch((m) => (m.gotDone || m.error ? m : { ...m, error: 'The answer stream ended before the agent finished. Please try again.' }))
    } catch (e) {
      const msg = ctrl.signal.aborted ? 'Stopped.' : (e as Error)?.message || String(e)
      patch((m) => ({ ...m, error: msg }))
    } finally {
      patch((m) => ({ ...m, streaming: false, steps: m.steps.map((s) => (s.status === 'running' ? { ...s, status: 'done' } : s)) }))
      if (abortRef.current === ctrl || abortRef.current === null) {
        setBusy(false)
        abortRef.current = null
      }
      refresh()
    }
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      send()
    }
  }

  const current = personas.find((p) => p.id === persona)
  const selectCls = 'min-w-0 max-w-[14rem] truncate rounded-md border border-slate-200 bg-white py-1 pl-2 pr-7 text-xs font-medium text-slate-700 outline-none transition hover:border-slate-300 focus:border-indigo-400 focus:ring-2 focus:ring-indigo-500/20 disabled:opacity-60'
  const empty = messages.length === 0 && !convLoading

  return (
    <div className="flex h-full flex-col bg-slate-50/40">
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-4xl space-y-6 p-4 md:p-6">
          {loadErr && <Alert>{loadErr}</Alert>}
          {!loadErr && personas.length === 0 && user && (
            <Alert>Your role ({user.roles.join(', ') || 'none'}) has no personas yet. Ask an admin to grant one.</Alert>
          )}
          {convLoading && (
            <div className="flex items-center gap-2 pt-10 text-sm text-slate-500">
              <Spinner className="h-4 w-4" /> Loading conversation...
            </div>
          )}
          {empty && personas.length > 0 && (
            <div className="pt-8 md:pt-14">
              <div className="text-center">
                <div className="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-indigo-600 text-white shadow-sm">
                  <Sparkles className="h-6 w-6" />
                </div>
                <h2 className="mt-4 text-xl font-semibold text-slate-900">Ask Insight Hub</h2>
                <p className="mx-auto mt-1 max-w-md text-sm text-slate-500">Answers cite the policy documents and query the database within your access policies. Pick a persona to start.</p>
              </div>
              <div className="mt-8 grid gap-3 sm:grid-cols-2">
                {personas.map((p) => (
                  <button
                    key={p.id}
                    onClick={() => setPersona(p.id)}
                    className={cx('rounded-xl border bg-white p-4 text-left shadow-sm transition', p.id === persona ? 'border-indigo-400 ring-2 ring-indigo-500/20' : 'border-slate-200 hover:border-slate-300')}
                  >
                    <div className="text-sm font-semibold text-slate-900">{p.name}</div>
                    <div className="mt-1 line-clamp-2 text-xs text-slate-500">{p.description}</div>
                    <div className="mt-2 flex flex-wrap gap-1">
                      {p.tools.slice(0, 5).map((t) => (
                        <Badge key={t}>{t}</Badge>
                      ))}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m) =>
            m.role === 'user' ? (
              <div key={m.id} className="flex justify-end">
                <div className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-indigo-600 px-4 py-2.5 text-sm text-white shadow-sm">{m.text}</div>
              </div>
            ) : (
              <AssistantMessage key={m.id} m={m} personaName={nameOf(m.persona)} modelName={modelName(m.model)} />
            ),
          )}
          <div ref={endRef} />
        </div>
      </div>

      {/* Composer: persona + model are part of the message box, so they read as settings for the next message */}
      <div className="px-3 pb-3 pt-1 md:px-6 md:pb-5">
        <div className="mx-auto max-w-4xl overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm transition focus-within:border-indigo-300 focus-within:ring-4 focus-within:ring-indigo-500/10">
          <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 bg-slate-50/70 px-3 py-2">
            <label className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
              <UserRound className="h-3.5 w-3.5" />
              <span className="sr-only sm:not-sr-only">Persona</span>
              <select className={selectCls} value={persona} onChange={(e) => setPersona(e.target.value)} disabled={!personas.length}>
                {personas.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
              <Cpu className="h-3.5 w-3.5" />
              <span className="sr-only sm:not-sr-only">Model</span>
              <select className={selectCls} value={model} onChange={(e) => setModel(e.target.value)} disabled={!models.length}>
                {providers.map((prov) => (
                  <optgroup key={prov} label={PROVIDER_LABEL[prov] ?? prov}>
                    {models
                      .filter((x) => x.provider === prov)
                      .map((x) => (
                        <option key={x.id} value={x.id}>
                          {x.label}
                        </option>
                      ))}
                  </optgroup>
                ))}
              </select>
            </label>
            {current && (
              <span className="hidden min-w-0 flex-1 truncate text-xs text-slate-500 lg:block" title={current.description}>
                {current.description}
              </span>
            )}
          </div>
          <div className="flex items-end gap-2 p-2">
            <textarea
              className="max-h-40 min-h-[44px] flex-1 resize-none bg-transparent px-2 py-2.5 text-sm text-slate-900 outline-none placeholder:text-slate-400 disabled:cursor-not-allowed"
              rows={1}
              placeholder={persona ? 'Ask a question... (Enter to send, Shift+Enter for a new line)' : 'No persona available'}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={onKey}
              disabled={!persona}
            />
            {busy ? (
              <button onClick={() => abortRef.current?.abort()} className={cx(btnGhost, 'h-10')} title="Stop">
                <Square className="h-4 w-4" />
              </button>
            ) : (
              <button onClick={send} disabled={!input.trim() || !persona} className={cx(btnPrimary, 'h-10')} title="Send">
                <Send className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>
        <div className="mx-auto mt-1.5 max-w-4xl px-1 text-[11px] text-slate-400">
          {routeId ? 'Switching persona or model keeps this conversation\'s memory.' : 'A new conversation starts with your first question.'}
        </div>
      </div>
    </div>
  )
}
