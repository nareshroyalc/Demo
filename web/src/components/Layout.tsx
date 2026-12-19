import { useEffect, useRef, useState, type ReactNode } from 'react'
import { NavLink, useMatch, useNavigate } from 'react-router-dom'
import { Check, Database, KeyRound, LogOut, MessageSquare, Pencil, Plus, Shield, Sparkles, Trash2, X } from 'lucide-react'
import { useAuth } from '../auth'
import { groupOf, relativeTime, useConversations, type Conversation } from '../conversations'
import { Badge, btnPrimary, cx } from './ui'

type Health = { ok: boolean; gemini_key?: boolean; agent_engine?: string; chat_model?: string }

function HealthBadge() {
  const [h, setH] = useState<Health | 'down' | null>(null)
  useEffect(() => {
    const load = () =>
      fetch('/health')
        .then((r) => (r.ok ? r.json() : Promise.reject()))
        .then(setH)
        .catch(() => setH('down'))
    load()
    const t = setInterval(load, 30000)
    return () => clearInterval(t)
  }, [])
  if (h === null) return <Badge>Checking...</Badge>
  if (h === 'down') return <Badge tone="red">API offline</Badge>
  const title = `engine: ${h.agent_engine ?? '?'}  model: ${h.chat_model ?? '?'}`
  return (
    <Badge tone={h.gemini_key ? 'green' : 'amber'} title={title}>
      <span className={cx('h-1.5 w-1.5 rounded-full', h.gemini_key ? 'bg-emerald-500' : 'bg-amber-500')} />
      {h.gemini_key ? 'Healthy' : 'No model key'}
    </Badge>
  )
}

function ConversationItem({ c, active }: { c: Conversation; active: boolean }) {
  const { rename, remove } = useConversations()
  const navigate = useNavigate()
  const [editing, setEditing] = useState(false)
  const [title, setTitle] = useState(c.title)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (editing) inputRef.current?.select()
  }, [editing])

  async function save() {
    const t = title.trim()
    setEditing(false)
    if (t && t !== c.title) await rename(c.id, t).catch(() => setTitle(c.title))
    else setTitle(c.title)
  }
  async function del() {
    if (!window.confirm(`Delete "${c.title}"? Its messages and memory are removed.`)) return
    await remove(c.id).catch((e) => alert((e as Error).message))
    if (active) navigate('/chat', { replace: true })
  }

  if (editing)
    return (
      <div className="flex items-center gap-1 rounded-lg bg-indigo-50 px-2 py-1.5">
        <input
          ref={inputRef}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') save()
            if (e.key === 'Escape') {
              setTitle(c.title)
              setEditing(false)
            }
          }}
          onBlur={save}
          maxLength={200}
          className="min-w-0 flex-1 rounded border border-indigo-300 bg-white px-1.5 py-0.5 text-sm text-slate-900 outline-none focus:ring-2 focus:ring-indigo-500/30"
        />
        <button onMouseDown={(e) => e.preventDefault()} onClick={save} title="Save" className="rounded p-1 text-slate-500 hover:bg-white hover:text-emerald-600">
          <Check className="h-3.5 w-3.5" />
        </button>
        <button
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => {
            setTitle(c.title)
            setEditing(false)
          }}
          title="Cancel"
          className="rounded p-1 text-slate-500 hover:bg-white hover:text-slate-900"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
    )

  return (
    <div className={cx('group relative flex items-center rounded-lg transition', active ? 'bg-indigo-50' : 'hover:bg-slate-100')}>
      <NavLink to={`/chat/${c.id}`} className="min-w-0 flex-1 px-3 py-2" title={c.title}>
        <div className={cx('truncate text-sm', active ? 'font-medium text-indigo-700' : 'text-slate-700')}>{c.title}</div>
        <div className="text-[11px] text-slate-400">{relativeTime(c.updated_at)}</div>
      </NavLink>
      <div className={cx('absolute right-1 top-1/2 flex -translate-y-1/2 gap-0.5 rounded-md pl-2', active ? 'bg-indigo-50' : 'bg-slate-100', 'opacity-0 transition group-hover:opacity-100 focus-within:opacity-100')}>
        <button
          onClick={() => {
            setTitle(c.title)
            setEditing(true)
          }}
          title="Rename"
          className="rounded p-1 text-slate-400 hover:bg-white hover:text-slate-700"
        >
          <Pencil className="h-3.5 w-3.5" />
        </button>
        <button onClick={del} title="Delete" className="rounded p-1 text-slate-400 hover:bg-white hover:text-rose-600">
          <Trash2 className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  )
}

function ConversationList() {
  const { items, loaded } = useConversations()
  const activeId = useMatch('/chat/:id')?.params.id
  if (!loaded) return <div className="px-3 py-2 text-xs text-slate-400">Loading chats...</div>
  if (!items.length) return <div className="px-3 py-2 text-xs text-slate-400">No conversations yet. Ask a question to start one.</div>
  const groups: { label: string; items: Conversation[] }[] = []
  for (const c of items) {
    const label = groupOf(c.updated_at)
    const g = groups.find((x) => x.label === label)
    if (g) g.items.push(c)
    else groups.push({ label, items: [c] })
  }
  return (
    <div className="space-y-4">
      {groups.map((g) => (
        <div key={g.label}>
          <div className="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wide text-slate-400">{g.label}</div>
          <div className="space-y-0.5">
            {g.items.map((c) => (
              <ConversationItem key={c.id} c={c} active={c.id === activeId} />
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

export default function Layout({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const links = [
    { to: '/chat', label: 'Chat', icon: MessageSquare },
    { to: '/semantic', label: 'Semantic layer', icon: Database },
    { to: '/access', label: 'My access', icon: KeyRound },
    ...(user?.is_admin ? [{ to: '/admin', label: 'Admin', icon: Shield }] : []),
  ]
  const navCls = ({ isActive }: { isActive: boolean }) =>
    cx('flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition', isActive ? 'bg-indigo-50 text-indigo-700' : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900')
  const name = user?.full_name || user?.email || ''

  return (
    <div className="flex h-full overflow-hidden">
      <aside className="hidden w-64 shrink-0 flex-col border-r border-slate-200 bg-white md:flex">
        <div className="flex h-16 items-center gap-2.5 border-b border-slate-200 px-5">
          <div className="grid h-8 w-8 place-items-center rounded-lg bg-indigo-600 text-white">
            <Sparkles className="h-4 w-4" />
          </div>
          <div className="leading-tight">
            <div className="text-sm font-semibold text-slate-900">Insight Hub</div>
            <div className="text-xs text-slate-500">Policy & Data Assistant</div>
          </div>
        </div>
        <div className="space-y-2 p-3 pb-2">
          <button onClick={() => navigate('/chat')} className={cx(btnPrimary, 'w-full justify-center')}>
            <Plus className="h-4 w-4" />
            New chat
          </button>
          <nav className="space-y-0.5">
            {links.map((l) => (
              <NavLink key={l.to} to={l.to} end={l.to === '/chat'} className={navCls}>
                <l.icon className="h-4 w-4" />
                {l.label}
              </NavLink>
            ))}
          </nav>
        </div>
        <div className="mx-3 border-t border-slate-200" />
        <div className="px-5 pb-1 pt-3 text-xs font-semibold text-slate-500">Your chats</div>
        <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
          <ConversationList />
        </div>
        <div className="border-t border-slate-200 px-4 py-3 text-xs text-slate-500">
          <div className="mb-1.5">System status</div>
          <HealthBadge />
        </div>
        <div className="flex items-center gap-2.5 border-t border-slate-200 p-3">
          <div className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-indigo-100 text-sm font-semibold text-indigo-700">{name.slice(0, 1).toUpperCase()}</div>
          <div className="min-w-0 flex-1 leading-tight">
            <div className="truncate text-sm font-medium text-slate-900" title={name}>{user?.full_name || user?.email}</div>
            <div className="mt-0.5 flex flex-wrap gap-1">
              {user?.roles.map((r) => (
                <Badge key={r} tone={r === 'admin' ? 'indigo' : 'gray'}>
                  {r}
                </Badge>
              ))}
            </div>
          </div>
          <button onClick={logout} title="Log out" className="shrink-0 rounded-lg p-2 text-slate-500 transition hover:bg-slate-100 hover:text-slate-900">
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-16 shrink-0 items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 md:hidden">
          <nav className="flex items-center gap-1 md:hidden">
            <div className="mr-2 grid h-8 w-8 place-items-center rounded-lg bg-indigo-600 text-white">
              <Sparkles className="h-4 w-4" />
            </div>
            {links.map((l) => (
              <NavLink key={l.to} to={l.to} className={navCls}>
                <l.icon className="h-4 w-4" />
              </NavLink>
            ))}
          </nav>
          <div className="hidden md:block" />
          <div className="flex items-center gap-3">
            <div className="md:hidden">
              <HealthBadge />
            </div>
            <div className="hidden items-center gap-1 sm:flex">
              {user?.roles.map((r) => (
                <Badge key={r} tone={r === 'admin' ? 'indigo' : 'gray'}>
                  {r}
                </Badge>
              ))}
            </div>
            <div className="flex items-center gap-2">
              <div className="grid h-8 w-8 place-items-center rounded-full bg-slate-200 text-sm font-semibold text-slate-700">{name.slice(0, 1).toUpperCase()}</div>
              <div className="hidden leading-tight lg:block">
                <div className="text-sm font-medium text-slate-900">{user?.full_name || user?.email}</div>
                {user?.full_name && <div className="text-xs text-slate-500">{user.email}</div>}
              </div>
            </div>
            <button onClick={logout} title="Log out" className="rounded-lg p-2 text-slate-500 transition hover:bg-slate-100 hover:text-slate-900">
              <LogOut className="h-4 w-4" />
            </button>
          </div>
        </header>
        <main className="min-h-0 flex-1 overflow-auto">{children}</main>
      </div>
    </div>
  )
}
