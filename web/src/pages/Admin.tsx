import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { BookOpen, Bot, Cable, Database, KeyRound, Plus, RefreshCw, ScrollText, Shield, Trash2, UserCog, Users } from 'lucide-react'
import { api, json } from '../api'
import { Alert, Badge, Card, Spinner, btnDanger, btnGhost, btnPrimary, cx, inputCls, type Tone } from '../components/ui'
import { PermissionsTab, PersonasTab, RolesAccessTab, SkillsTab } from './AdminAccess'
import { DataAccessTab } from './DataAccess'
import { AdminMcpTokensTab } from '../components/McpTokens'

type AdminUser = { id: string; email: string; full_name: string; attributes: Record<string, unknown> | null; is_active: boolean; created_at: string; roles: string[] }
type Role = { name: string; description: string }
type Row = Record<string, unknown>
type Note = { msg: string; err?: boolean } | null

const show = (v: unknown) => (v === null || v === undefined ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v))
const thCls = 'whitespace-nowrap px-4 py-3'
const theadCls = 'bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500'

function useRoles() {
  const [roles, setRoles] = useState<Role[]>([])
  useEffect(() => {
    api<Role[]>('/api/admin/roles').then(setRoles).catch(() => setRoles([]))
  }, [])
  return roles
}

function StateRow({ cols, rows, empty }: { cols: number; rows: unknown[] | null; empty: string }) {
  if (rows && rows.length) return null
  return (
    <tr>
      <td className="px-4 py-6 text-slate-500" colSpan={cols}>
        {rows === null ? <Spinner /> : empty}
      </td>
    </tr>
  )
}

// ---------------------------------------------------------------- users
function UserRow({ u, roles, onChanged }: { u: AdminUser; roles: Role[]; onChanged: (msg: string, err?: boolean) => void }) {
  const { region: initialRegion, ...rest } = u.attributes ?? {}
  const [region, setRegion] = useState(show(initialRegion))
  const [other, setOther] = useState(JSON.stringify(rest))
  const [busy, setBusy] = useState(false)

  async function run(fn: () => Promise<unknown>, ok: string) {
    setBusy(true)
    try {
      await fn()
      onChanged(ok)
    } catch (e) {
      onChanged((e as Error).message, true)
    } finally {
      setBusy(false)
    }
  }

  function toggle(role: string) {
    const next = u.roles.includes(role) ? u.roles.filter((r) => r !== role) : [...u.roles, role]
    run(() => api(`/api/admin/users/${u.id}/roles`, json('PUT', { roles: next })), `Roles for ${u.email}: ${next.join(', ') || 'none'}`)
  }

  function saveAttrs() {
    let obj: Record<string, unknown>
    try {
      obj = other.trim() ? JSON.parse(other) : {}
      if (typeof obj !== 'object' || obj === null || Array.isArray(obj)) throw new Error()
    } catch {
      onChanged('Other attributes must be a JSON object, e.g. {"department": "ops"}', true)
      return
    }
    if (region.trim()) obj.region = region.trim()
    run(() => api(`/api/admin/users/${u.id}/attributes`, json('PUT', obj)), `Attributes saved for ${u.email}`)
  }

  return (
    <tr className="align-top">
      <td className="px-4 py-3">
        <div className="font-medium text-slate-900">{u.full_name || u.email}</div>
        <div className="text-xs text-slate-500">{u.email}</div>
        {!u.is_active && <Badge tone="red">inactive</Badge>}
      </td>
      <td className="px-4 py-3">
        <div className="flex flex-wrap gap-1.5">
          {roles.map((r) => (
            <button
              key={r.name}
              disabled={busy}
              title={r.description}
              onClick={() => toggle(r.name)}
              className={cx(
                'rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset transition',
                u.roles.includes(r.name) ? 'bg-indigo-600 text-white ring-indigo-600' : 'bg-white text-slate-600 ring-slate-300 hover:bg-slate-50',
              )}
            >
              {r.name}
            </button>
          ))}
        </div>
      </td>
      <td className="px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <input className={cx(inputCls, 'w-28 py-1.5')} placeholder="region" value={region} onChange={(e) => setRegion(e.target.value)} />
          <input className={cx(inputCls, 'w-56 py-1.5 font-mono text-xs')} placeholder='{"key": "value"}' value={other} onChange={(e) => setOther(e.target.value)} />
          <button className={cx(btnGhost, 'py-1.5')} disabled={busy} onClick={saveAttrs}>
            {busy ? <Spinner /> : 'Save'}
          </button>
        </div>
      </td>
    </tr>
  )
}

function UsersTab() {
  const roles = useRoles()
  const [users, setUsers] = useState<AdminUser[] | null>(null)
  const [note, setNote] = useState<Note>(null)
  const load = useCallback(() => {
    api<AdminUser[]>('/api/admin/users')
      .then(setUsers)
      .catch((e) => setNote({ msg: (e as Error).message, err: true }))
  }, [])
  useEffect(load, [load])
  return (
    <div className="space-y-4">
      {note && <Alert tone={note.err ? 'red' : 'green'}>{note.msg}</Alert>}
      <Card className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className={theadCls}>
            <tr>
              <th className={thCls}>User</th>
              <th className={thCls}>Roles (click to toggle)</th>
              <th className={thCls}>Attributes</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            <StateRow cols={3} rows={users} empty="No users." />
            {users?.map((u) => (
              <UserRow
                key={u.id + u.roles.join() + JSON.stringify(u.attributes)}
                u={u}
                roles={roles}
                onChanged={(msg, err) => {
                  setNote({ msg, err })
                  load()
                }}
              />
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  )
}

// ---------------------------------------------------------------- policies
type Field = { name: string; type?: 'json' | 'select' | 'role'; options?: string[]; placeholder?: string; required?: boolean }
const CLASSES = ['public', 'internal', 'confidential']
const KINDS: { kind: string; label: string; hint: string; fields: Field[] }[] = [
  {
    kind: 'rows',
    label: 'Row scope',
    hint: 'Limit which rows a role or a user can see in a table.',
    fields: [
      { name: 'subject_type', type: 'select', options: ['role', 'user'] },
      { name: 'subject', placeholder: 'role name or user id', required: true },
      { name: 'table_name', required: true },
      { name: 'column_name', required: true },
      { name: 'allowed_values', type: 'json', placeholder: '["East"]', required: true },
      { name: 'via_table', placeholder: 'optional' },
      { name: 'via_column', placeholder: 'optional' },
    ],
  },
  { kind: 'masks', label: 'Column masks', hint: 'Mask a column for a role.', fields: [{ name: 'role', type: 'role' }, { name: 'table_name', required: true }, { name: 'column_name', required: true }] },
  {
    kind: 'docs',
    label: 'Doc classification',
    hint: 'Classify a document as public, internal or confidential.',
    fields: [{ name: 'doc', placeholder: 'file.pdf', required: true }, { name: 'classification', type: 'select', options: CLASSES }, { name: 'department', placeholder: 'optional' }],
  },
  { kind: 'doc-access', label: 'Doc access', hint: 'Which classifications a role may read.', fields: [{ name: 'role', type: 'role' }, { name: 'classification', type: 'select', options: CLASSES }] },
  {
    kind: 'tables',
    label: 'Table grants',
    hint: 'Tables (and optionally columns) a role may query.',
    fields: [{ name: 'role', type: 'role' }, { name: 'table_name', required: true }, { name: 'columns', type: 'json', placeholder: 'empty = all, or ["id","name"]' }],
  },
  { kind: 'role-personas', label: 'Role personas', hint: 'Personas a role may chat as.', fields: [{ name: 'role', type: 'role' }, { name: 'persona', required: true }] },
]

function PoliciesTab() {
  const roles = useRoles()
  const [kind, setKind] = useState(KINDS[0].kind)
  const spec = KINDS.find((k) => k.kind === kind)!
  const [rows, setRows] = useState<Row[] | null>(null)
  const [form, setForm] = useState<Record<string, string>>({})
  const [note, setNote] = useState<Note>(null)

  const load = useCallback(() => {
    setRows(null)
    api<Row[]>(`/api/admin/policies/${kind}`)
      .then(setRows)
      .catch((e) => setNote({ msg: (e as Error).message, err: true }))
  }, [kind])
  useEffect(() => {
    setForm({})
    setNote(null)
    load()
  }, [load])

  const value = (f: Field) => form[f.name] ?? (f.type === 'select' ? f.options![0] : f.type === 'role' ? (roles[0]?.name ?? '') : '')

  async function create(e: FormEvent) {
    e.preventDefault()
    const body: Row = {}
    for (const f of spec.fields) {
      const v = value(f).trim()
      if (!v) {
        if (f.required || f.type === 'role') return setNote({ msg: `${f.name} is required`, err: true })
        continue
      }
      if (f.type === 'json') {
        try {
          body[f.name] = JSON.parse(v)
        } catch {
          return setNote({ msg: `${f.name} must be valid JSON, e.g. ${f.placeholder}`, err: true })
        }
      } else body[f.name] = v
    }
    try {
      await api(`/api/admin/policies/${kind}`, json('POST', body))
      setNote({ msg: `${spec.label}: created` })
      setForm({})
      load()
    } catch (err) {
      setNote({ msg: (err as Error).message, err: true })
    }
  }

  async function remove(r: Row) {
    const pid = String(kind === 'docs' ? r.doc : r.id)
    if (!confirm(`Delete ${spec.label} ${pid}?`)) return
    try {
      await api(`/api/admin/policies/${kind}/${encodeURIComponent(pid)}`, json('DELETE'))
      setNote({ msg: `${spec.label}: deleted ${pid}` })
      load()
    } catch (err) {
      setNote({ msg: (err as Error).message, err: true })
    }
  }

  const cols = rows && rows.length ? Object.keys(rows[0]) : [...(kind === 'docs' ? [] : ['id']), ...spec.fields.map((f) => f.name)]

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2">
        {KINDS.map((k) => (
          <button
            key={k.kind}
            onClick={() => setKind(k.kind)}
            className={cx('rounded-full px-3 py-1 text-sm font-medium transition', k.kind === kind ? 'bg-indigo-600 text-white' : 'bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-50')}
          >
            {k.label}
          </button>
        ))}
      </div>
      <p className="text-sm text-slate-500">{spec.hint}</p>
      {note && <Alert tone={note.err ? 'red' : 'green'}>{note.msg}</Alert>}

      <Card className="p-4">
        <form onSubmit={create} className="flex flex-wrap items-end gap-3">
          {spec.fields.map((f) => (
            <label key={f.name} className="block">
              <span className="mb-1 block text-xs font-medium text-slate-600">
                {f.name}
                {f.required && ' *'}
              </span>
              {f.type === 'select' || f.type === 'role' ? (
                <select className={cx(inputCls, 'w-40 py-1.5')} value={value(f)} onChange={(e) => setForm({ ...form, [f.name]: e.target.value })}>
                  {(f.type === 'role' ? roles.map((r) => r.name) : f.options!).map((o) => (
                    <option key={o}>{o}</option>
                  ))}
                </select>
              ) : (
                <input
                  className={cx(inputCls, 'w-40 py-1.5', f.type === 'json' && 'font-mono text-xs')}
                  placeholder={f.placeholder}
                  value={value(f)}
                  onChange={(e) => setForm({ ...form, [f.name]: e.target.value })}
                />
              )}
            </label>
          ))}
          <button type="submit" className={btnPrimary}>
            <Plus className="h-4 w-4" />
            Add
          </button>
        </form>
      </Card>

      <Card className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className={theadCls}>
            <tr>
              {cols.map((c) => (
                <th key={c} className={thCls}>
                  {c}
                </th>
              ))}
              <th className={thCls} />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            <StateRow cols={cols.length + 1} rows={rows} empty="No rows yet." />
            {rows?.map((r, i) => (
              <tr key={String(r.id ?? r.doc ?? i)}>
                {cols.map((c) => (
                  <td key={c} className="px-4 py-2 font-mono text-xs text-slate-700">
                    {show(r[c])}
                  </td>
                ))}
                <td className="px-4 py-2 text-right">
                  <button className={cx(btnDanger, 'py-1')} onClick={() => remove(r)} title="Delete">
                    <Trash2 className="h-4 w-4" />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  )
}

// ---------------------------------------------------------------- audit
const EVENTS = ['', 'ALLOW', 'DENY', 'MASK', 'LOGIN_SUCCEEDED', 'LOGIN_FAILED', 'LOGOUT', 'USER_REGISTERED', 'POLICY_CHANGED',
  'PERMISSION_CREATED', 'PERMISSION_UPDATED', 'PERMISSION_DELETED', 'PERMISSION_ATTACHED', 'PERMISSION_DETACHED', 'ROLE_CREATED']
const eventTone = (t: string): Tone =>
  t.includes('DENY') || t.includes('FAILED') ? 'red' : t.includes('MASK') ? 'amber' : t.includes('ALLOW') || t.includes('SUCCEEDED') ? 'green' : t.includes('POLICY') || t.includes('PERMISSION') || t.includes('ROLE_') ? 'indigo' : 'gray'

function AuditTab() {
  const [rows, setRows] = useState<Row[] | null>(null)
  const [type, setType] = useState('')
  const [err, setErr] = useState('')
  const load = useCallback(() => {
    setRows(null)
    api<Row[]>(`/api/admin/audit?limit=200${type ? `&event_type=${encodeURIComponent(type)}` : ''}`)
      .then(setRows)
      .catch((e) => setErr((e as Error).message))
  }, [type])
  useEffect(load, [load])
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <select className={cx(inputCls, 'w-56 py-1.5')} value={type} onChange={(e) => setType(e.target.value)}>
          {EVENTS.map((e) => (
            <option key={e} value={e}>
              {e || 'All events'}
            </option>
          ))}
        </select>
        <button className={btnGhost} onClick={load}>
          <RefreshCw className="h-4 w-4" />
          Refresh
        </button>
      </div>
      {err && <Alert>{err}</Alert>}
      <Card className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className={theadCls}>
            <tr>
              {['Time', 'Event', 'Actor', 'Roles', 'Target', 'Trace', 'Details'].map((h) => (
                <th key={h} className={thCls}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            <StateRow cols={7} rows={rows} empty="No events." />
            {rows?.map((r) => (
              <tr key={String(r.id)} className="align-top">
                <td className="whitespace-nowrap px-4 py-2 text-xs text-slate-500">{r.created_at ? new Date(String(r.created_at)).toLocaleString() : ''}</td>
                <td className="px-4 py-2">
                  <Badge tone={eventTone(String(r.event_type))}>{String(r.event_type)}</Badge>
                </td>
                <td className="px-4 py-2 font-mono text-xs text-slate-600" title={show(r.actor_user_id)}>
                  {show(r.actor_user_id).slice(0, 8)}
                </td>
                <td className="px-4 py-2 text-xs text-slate-600">{show(r.actor_roles)}</td>
                <td className="px-4 py-2 font-mono text-xs text-slate-700">{show(r.target)}</td>
                <td className="px-4 py-2 font-mono text-xs text-slate-500" title={show(r.trace_id)}>
                  {show(r.trace_id).slice(0, 8)}
                </td>
                <td className="max-w-md truncate px-4 py-2 font-mono text-xs text-slate-500" title={show(r.details)}>
                  {show(r.details)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  )
}

const TABS = [
  { id: 'users', label: 'Users', icon: Users },
  { id: 'roles', label: 'Role permissions', icon: UserCog },
  { id: 'data', label: 'Data access', icon: Database },
  { id: 'permissions', label: 'All permissions (advanced)', icon: KeyRound },
  { id: 'personas', label: 'Personas', icon: Bot },
  { id: 'skills', label: 'Skills', icon: BookOpen },
  { id: 'policies', label: 'Policies', icon: Shield },
  { id: 'mcp-tokens', label: 'MCP tokens', icon: Cable },
  { id: 'audit', label: 'Audit log', icon: ScrollText },
] as const

export default function Admin() {
  const [tab, setTab] = useState<(typeof TABS)[number]['id']>('users')
  const [focusRole, setFocusRole] = useState<string | undefined>()
  const openRole = (r: string) => {
    setFocusRole(r)
    setTab('roles')
  }
  return (
    <div className="mx-auto max-w-7xl space-y-6 p-4 md:p-8">
      <div>
        <h1 className="text-2xl font-semibold text-slate-900">Administration</h1>
        <p className="mt-1 text-sm text-slate-500">Two levels of access: role permissions (what a role can do: personas, skills, tools, documents) and data access (which tables, columns and rows it can see). Changes apply immediately.</p>
      </div>
      <div className="flex gap-1 overflow-x-auto border-b border-slate-200">
        {TABS.map((t) => (
          <button
            key={t.id}
            onClick={() => setTab(t.id)}
            className={cx('-mb-px flex shrink-0 items-center gap-2 border-b-2 px-4 py-2 text-sm font-medium transition', tab === t.id ? 'border-indigo-600 text-indigo-700' : 'border-transparent text-slate-500 hover:text-slate-800')}
          >
            <t.icon className="h-4 w-4" />
            {t.label}
          </button>
        ))}
      </div>
      {tab === 'users' ? (
        <UsersTab />
      ) : tab === 'roles' ? (
        <RolesAccessTab initialRole={focusRole} />
      ) : tab === 'data' ? (
        <DataAccessTab />
      ) : tab === 'permissions' ? (
        <PermissionsTab />
      ) : tab === 'personas' ? (
        <PersonasTab onOpenRole={openRole} />
      ) : tab === 'skills' ? (
        <SkillsTab onOpenRole={openRole} />
      ) : tab === 'policies' ? (
        <PoliciesTab />
      ) : tab === 'mcp-tokens' ? (
        <AdminMcpTokensTab />
      ) : (
        <AuditTab />
      )}
    </div>
  )
}
