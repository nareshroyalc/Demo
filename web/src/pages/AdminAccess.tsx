// Admin tabs for personas, skills, dynamic permissions and role access (backed by app/access_admin.py).
import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { CheckCircle2, Eye, Pencil, Plus, RefreshCw, Search, Trash2, X } from 'lucide-react'
import { api, json } from '../api'
import { Alert, Badge, Card, Spinner, btnDanger, btnGhost, btnPrimary, cx, inputCls, type Tone } from '../components/ui'

export type Perm = {
  id: number
  key: string
  type: string
  resource: string
  config: Record<string, unknown>
  description: string
  enabled: boolean
  created_by: string | null
  created_at: string
  roles?: string[]
}
type RoleAccess = { name: string; description: string; users: number; permissions: Perm[] }
type Preview = {
  subject: Record<string, unknown>
  is_admin: boolean
  personas: string[]
  skills: string[]
  tools: string[]
  tables: { table: string; columns: string[] | null; row_filters: unknown[]; masked: string[] }[]
  documents: string[]
  custom: string[]
  version: number
}
type AdminPersona = {
  id: string
  name: string
  description: string
  tools: string[]
  skills: string[]
  instructions: string
  summary: string
  skill_details: { name: string; description: string }[]
  roles: string[]
  permission_id: number | null
  permission_enabled: boolean
}
type AdminSkill = {
  name: string
  description: string
  body: string
  personas: { id: string; name: string }[]
  tools: string[]
  roles: string[]
  permission_id: number | null
  permission_enabled: boolean
}
type OpenRole = (role: string) => void

export const PERM_TYPES = ['persona', 'skill', 'tool', 'table', 'column', 'row_filter', 'mask', 'document', 'custom'] as const
const TYPE_LABEL: Record<string, string> = {
  persona: 'Personas', skill: 'Skills', tool: 'Tools', table: 'Tables', column: 'Columns', row_filter: 'Row filters', mask: 'Masks', document: 'Documents', custom: 'Custom',
}
const TYPE_TONE: Record<string, Tone> = { persona: 'indigo', skill: 'indigo', tool: 'green', table: 'amber', column: 'amber', row_filter: 'red', mask: 'red', document: 'gray', custom: 'gray' }
const TOOLS = ['search_docs', 'list_documents', 'get_document_page', 'find_relevant_tables', 'list_tables', 'describe_table', 'run_sql']
const CLASSES = ['public', 'internal', 'confidential']
// Level 1 (what a role can DO). Data types (table/column/row_filter/mask) live in the Data access tab.
const FEATURE_TYPES = ['persona', 'skill', 'tool', 'document', 'custom'] as const
const DATA_TYPES = ['table', 'column', 'row_filter', 'mask']
const theadCls = 'bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500'
const thCls = 'whitespace-nowrap px-4 py-3'

// ---------------------------------------------------------------- shared bits
function useToast() {
  const [toast, setToast] = useState<{ msg: string; err?: boolean } | null>(null)
  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(null), 3500)
    return () => clearTimeout(t)
  }, [toast])
  const node = toast ? (
    <div
      className={cx(
        'fixed bottom-6 right-6 z-50 flex max-w-sm items-start gap-2 rounded-lg px-4 py-3 text-sm shadow-lg ring-1',
        toast.err ? 'bg-rose-50 text-rose-800 ring-rose-200' : 'bg-emerald-50 text-emerald-800 ring-emerald-200',
      )}
    >
      {!toast.err && <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />}
      <span>{toast.msg}</span>
    </div>
  ) : null
  return { notify: (msg: string, err?: boolean) => setToast({ msg, err }), node }
}

function RoleLinks({ roles, onOpenRole }: { roles: string[]; onOpenRole: OpenRole }) {
  if (!roles.length) return <span className="text-xs text-slate-400">no role</span>
  return (
    <div className="flex flex-wrap gap-1">
      {roles.map((r) => (
        <button key={r} onClick={() => onOpenRole(r)} title="Open in Roles & access" className="rounded-full bg-indigo-50 px-2 py-0.5 text-xs font-medium text-indigo-700 ring-1 ring-inset ring-indigo-200 hover:bg-indigo-100">
          {r}
        </button>
      ))}
    </div>
  )
}

function Chips({ items, tone = 'gray', empty = 'none' }: { items: string[]; tone?: Tone; empty?: string }) {
  if (!items.length) return <span className="text-xs text-slate-400">{empty}</span>
  return (
    <div className="flex flex-wrap gap-1">
      {items.map((i) => (
        <Badge key={i} tone={tone}>
          {i}
        </Badge>
      ))}
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <div className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</div>
      {children}
    </div>
  )
}

function Drawer({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-slate-900/20" onClick={onClose}>
      <div className="h-full w-full max-w-xl overflow-y-auto bg-white p-6 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold text-slate-900">{title}</h2>
          <button className={btnGhost} onClick={onClose} title="Close">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="space-y-5">{children}</div>
      </div>
    </div>
  )
}

const permLabel = (p: Perm) => p.key.replace(/^[a-z_]+:/, '')

// ---------------------------------------------------------------- personas
export function PersonasTab({ onOpenRole }: { onOpenRole: OpenRole }) {
  const [rows, setRows] = useState<AdminPersona[] | null>(null)
  const [err, setErr] = useState('')
  const [open, setOpen] = useState<AdminPersona | null>(null)
  useEffect(() => {
    api<AdminPersona[]>('/api/admin/personas').then(setRows).catch((e) => setErr((e as Error).message))
  }, [])
  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-500">Personas are defined in personas/*.md. A role may chat as a persona when it holds the persona permission; the persona's tools and skills are further narrowed to the tool and skill permissions of the role.</p>
      {err && <Alert>{err}</Alert>}
      {rows === null && !err && <Spinner />}
      <div className="grid gap-4 md:grid-cols-2">
        {rows?.map((p) => (
          <Card key={p.id} className="flex flex-col gap-3 p-4">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="font-semibold text-slate-900">{p.name}</div>
                <div className="font-mono text-xs text-slate-500">{p.id}</div>
              </div>
              <button className={cx(btnGhost, 'py-1')} onClick={() => setOpen(p)}>
                <Eye className="h-4 w-4" />
                Details
              </button>
            </div>
            <p className="text-sm text-slate-600">{p.description}</p>
            <Section title="Tools">
              <Chips items={p.tools} tone="green" />
            </Section>
            <Section title="Skills">
              <Chips items={p.skills} tone="indigo" />
            </Section>
            <Section title="Roles that can use it">
              <RoleLinks roles={p.roles} onOpenRole={onOpenRole} />
            </Section>
          </Card>
        ))}
      </div>
      {open && (
        <Drawer title={open.name} onClose={() => setOpen(null)}>
          <p className="text-sm text-slate-600">{open.description}</p>
          <Section title="Permission">
            {open.permission_id ? (
              <span className="font-mono text-xs">
                persona:{open.id} {!open.permission_enabled && <Badge tone="red">disabled</Badge>}
              </span>
            ) : (
              <span className="text-xs text-slate-400">no permission row yet: create one in Permissions</span>
            )}
          </Section>
          <Section title="Roles that can use it">
            <RoleLinks roles={open.roles} onOpenRole={(r) => (setOpen(null), onOpenRole(r))} />
          </Section>
          <Section title="Allowed tools">
            <Chips items={open.tools} tone="green" />
          </Section>
          <Section title="Skills">
            <ul className="space-y-1 text-sm">
              {open.skill_details.map((s) => (
                <li key={s.name}>
                  <span className="font-medium text-slate-800">{s.name}</span> <span className="text-slate-500">{s.description}</span>
                </li>
              ))}
            </ul>
          </Section>
          <Section title="Instructions (system prompt addition)">
            <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-xs text-slate-700">{open.instructions || '(none)'}</pre>
          </Section>
        </Drawer>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- skills
export function SkillsTab({ onOpenRole }: { onOpenRole: OpenRole }) {
  const [rows, setRows] = useState<AdminSkill[] | null>(null)
  const [err, setErr] = useState('')
  const [open, setOpen] = useState<AdminSkill | null>(null)
  useEffect(() => {
    api<AdminSkill[]>('/api/admin/skills').then(setRows).catch((e) => setErr((e as Error).message))
  }, [])
  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-500">Skills are playbooks in skills/*/SKILL.md that personas load into the prompt. A role gets a skill only when it holds the skill permission.</p>
      {err && <Alert>{err}</Alert>}
      <Card className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className={theadCls}>
            <tr>
              {['Skill', 'Used by personas', 'Tools (via personas)', 'Roles', ''].map((h) => (
                <th key={h} className={thCls}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows === null && !err && (
              <tr>
                <td className="px-4 py-6" colSpan={5}>
                  <Spinner />
                </td>
              </tr>
            )}
            {rows?.map((s) => (
              <tr key={s.name} className="align-top">
                <td className="px-4 py-3">
                  <div className="font-medium text-slate-900">{s.name}</div>
                  <div className="max-w-sm text-xs text-slate-500">{s.description}</div>
                </td>
                <td className="px-4 py-3">
                  <Chips items={s.personas.map((p) => p.name)} tone="indigo" />
                </td>
                <td className="px-4 py-3">
                  <Chips items={s.tools} tone="green" />
                </td>
                <td className="px-4 py-3">
                  <RoleLinks roles={s.roles} onOpenRole={onOpenRole} />
                </td>
                <td className="px-4 py-3 text-right">
                  <button className={cx(btnGhost, 'py-1')} onClick={() => setOpen(s)}>
                    <Eye className="h-4 w-4" />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      {open && (
        <Drawer title={open.name} onClose={() => setOpen(null)}>
          <p className="text-sm text-slate-600">{open.description}</p>
          <Section title="Roles that hold it">
            <RoleLinks roles={open.roles} onOpenRole={(r) => (setOpen(null), onOpenRole(r))} />
          </Section>
          <Section title="Personas">
            <Chips items={open.personas.map((p) => p.name)} tone="indigo" />
          </Section>
          <Section title="Playbook">
            <pre className="max-h-[28rem] overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-xs text-slate-700">{open.body}</pre>
          </Section>
        </Drawer>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- permissions
type Draft = { type: string; resource: string; column: string; values: string; via_table: string; via_column: string; description: string; roles: string[] }
const emptyDraft: Draft = { type: 'table', resource: '', column: '', values: '', via_table: '', via_column: '', description: '', roles: [] }

export function PermissionsTab() {
  const [rows, setRows] = useState<Perm[] | null>(null)
  const [type, setType] = useState('')
  const [q, setQ] = useState('')
  const [draft, setDraft] = useState<Draft>(emptyDraft)
  const [showForm, setShowForm] = useState(false)
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null)
  const [opts, setOpts] = useState<{ personas: string[]; skills: string[]; tables: string[]; roles: string[] }>({ personas: [], skills: [], tables: [], roles: [] })
  const { notify, node } = useToast()

  const load = useCallback(() => {
    const qs = new URLSearchParams()
    if (type) qs.set('type', type)
    if (q.trim()) qs.set('q', q.trim())
    api<Perm[]>(`/api/admin/permissions?${qs}`)
      .then(setRows)
      .catch((e) => notify((e as Error).message, true))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [type, q])
  useEffect(() => {
    const t = setTimeout(load, 200)
    return () => clearTimeout(t)
  }, [load])
  useEffect(() => {
    Promise.all([
      api<AdminPersona[]>('/api/admin/personas').catch(() => []),
      api<AdminSkill[]>('/api/admin/skills').catch(() => []),
      api<{ table: string }[]>('/api/tables').catch(() => []),
      api<{ name: string }[]>('/api/admin/roles').catch(() => []),
    ]).then(([p, s, t, r]) => setOpts({ personas: p.map((x) => x.id), skills: s.map((x) => x.name), tables: t.map((x) => x.table), roles: r.map((x) => x.name) }))
  }, [])

  const set = (k: keyof Draft, v: string | string[]) => setDraft((d) => ({ ...d, [k]: v }))
  const needsColumn = ['column', 'mask', 'row_filter'].includes(draft.type)
  const isData = ['table', 'column', 'mask', 'row_filter'].includes(draft.type)
  const choices = draft.type === 'persona' ? opts.personas : draft.type === 'skill' ? opts.skills : draft.type === 'tool' ? TOOLS : draft.type === 'document' ? CLASSES : null

  async function create(e: FormEvent) {
    e.preventDefault()
    const body: Record<string, unknown> = { type: draft.type, resource: draft.resource.trim(), description: draft.description, roles: draft.roles }
    if (needsColumn) body.column = draft.column.trim()
    if (draft.type === 'row_filter') {
      if (draft.via_table.trim()) Object.assign(body, { via_table: draft.via_table.trim(), via_column: draft.via_column.trim() })
      else {
        try {
          const v = JSON.parse(draft.values || '[]')
          body.values = Array.isArray(v) ? v : [v]
        } catch {
          body.values = draft.values.split(',').map((x) => x.trim()).filter(Boolean)
        }
      }
    }
    try {
      const p = await api<Perm>('/api/admin/permissions', json('POST', body))
      notify(`Created ${p.key}${draft.roles.length ? ` and attached to ${draft.roles.join(', ')}` : ''}`)
      setDraft({ ...emptyDraft, type: draft.type })
      setShowForm(false)
      load()
    } catch (err) {
      notify((err as Error).message, true)
    }
  }

  async function patch(p: Perm, body: Record<string, unknown>, msg: string) {
    try {
      await api(`/api/admin/permissions/${p.id}`, json('PATCH', body))
      notify(msg)
      setEditing(null)
      load()
    } catch (err) {
      notify((err as Error).message, true)
    }
  }

  async function remove(p: Perm) {
    const held = p.roles?.length ? `\nIt is attached to: ${p.roles.join(', ')}. Those roles lose this access immediately.` : ''
    if (!confirm(`Delete permission ${p.key}?${held}`)) return
    try {
      await api(`/api/admin/permissions/${p.id}`, json('DELETE'))
      notify(`Deleted ${p.key}`)
      load()
    } catch (err) {
      notify((err as Error).message, true)
    }
  }

  return (
    <div className="space-y-4">
      {node}
      <div className="flex flex-wrap items-center gap-2">
        {['', ...PERM_TYPES].map((t) => (
          <button
            key={t || 'all'}
            onClick={() => setType(t)}
            className={cx('rounded-full px-3 py-1 text-sm font-medium transition', t === type ? 'bg-indigo-600 text-white' : 'bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-50')}
          >
            {t ? TYPE_LABEL[t] : 'All'}
          </button>
        ))}
        <div className="relative ml-auto">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
          <input className={cx(inputCls, 'w-56 py-1.5 pl-8')} placeholder="Search key or description" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <button className={btnPrimary} onClick={() => setShowForm((v) => !v)}>
          <Plus className="h-4 w-4" />
          New permission
        </button>
      </div>

      {showForm && (
        <Card className="p-4">
          <form onSubmit={create} className="space-y-3">
            <div className="flex flex-wrap items-end gap-3">
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-slate-600">type</span>
                <select className={cx(inputCls, 'w-36 py-1.5')} value={draft.type} onChange={(e) => setDraft({ ...emptyDraft, type: e.target.value, roles: draft.roles })}>
                  {PERM_TYPES.map((t) => (
                    <option key={t}>{t}</option>
                  ))}
                </select>
              </label>
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-slate-600">{isData ? 'table *' : draft.type === 'custom' ? 'key *' : `${draft.type} *`}</span>
                {choices ? (
                  <select className={cx(inputCls, 'w-48 py-1.5')} value={draft.resource} onChange={(e) => set('resource', e.target.value)}>
                    <option value="">choose...</option>
                    {choices.map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                ) : (
                  <>
                    <input className={cx(inputCls, 'w-48 py-1.5')} list={isData ? 'perm-tables' : undefined} placeholder={isData ? 'orders' : 'export:csv'} value={draft.resource} onChange={(e) => set('resource', e.target.value)} />
                    <datalist id="perm-tables">
                      {opts.tables.map((t) => (
                        <option key={t} value={t} />
                      ))}
                    </datalist>
                  </>
                )}
              </label>
              {needsColumn && (
                <label className="block">
                  <span className="mb-1 block text-xs font-medium text-slate-600">column *</span>
                  <input className={cx(inputCls, 'w-36 py-1.5')} placeholder="region" value={draft.column} onChange={(e) => set('column', e.target.value)} />
                </label>
              )}
              {draft.type === 'row_filter' && (
                <>
                  <label className="block">
                    <span className="mb-1 block text-xs font-medium text-slate-600">values (JSON or comma list)</span>
                    <input className={cx(inputCls, 'w-48 py-1.5 font-mono text-xs')} placeholder='["$user.region"] or East, West' value={draft.values} onChange={(e) => set('values', e.target.value)} />
                  </label>
                  <span className="pb-2 text-xs text-slate-400">or</span>
                  <label className="block">
                    <span className="mb-1 block text-xs font-medium text-slate-600">via_table</span>
                    <input className={cx(inputCls, 'w-32 py-1.5')} list="perm-tables" placeholder="orders" value={draft.via_table} onChange={(e) => set('via_table', e.target.value)} />
                  </label>
                  <label className="block">
                    <span className="mb-1 block text-xs font-medium text-slate-600">via_column</span>
                    <input className={cx(inputCls, 'w-32 py-1.5')} placeholder="order_id" value={draft.via_column} onChange={(e) => set('via_column', e.target.value)} />
                  </label>
                </>
              )}
              <label className="block grow">
                <span className="mb-1 block text-xs font-medium text-slate-600">description</span>
                <input className={cx(inputCls, 'w-full py-1.5')} value={draft.description} onChange={(e) => set('description', e.target.value)} />
              </label>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="mr-1 text-xs font-medium text-slate-600">Attach to roles now:</span>
              {opts.roles.map((r) => (
                <button
                  type="button"
                  key={r}
                  onClick={() => set('roles', draft.roles.includes(r) ? draft.roles.filter((x) => x !== r) : [...draft.roles, r])}
                  className={cx('rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset transition', draft.roles.includes(r) ? 'bg-indigo-600 text-white ring-indigo-600' : 'bg-white text-slate-600 ring-slate-300 hover:bg-slate-50')}
                >
                  {r}
                </button>
              ))}
              <button type="submit" className={cx(btnPrimary, 'ml-auto')}>
                Create
              </button>
            </div>
          </form>
        </Card>
      )}

      <Card className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className={theadCls}>
            <tr>
              {['Permission', 'Type', 'Description', 'Roles', 'Enabled', ''].map((h) => (
                <th key={h} className={thCls}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(rows === null || rows.length === 0) && (
              <tr>
                <td className="px-4 py-6 text-slate-500" colSpan={6}>
                  {rows === null ? <Spinner /> : 'No permissions match.'}
                </td>
              </tr>
            )}
            {rows?.map((p) => (
              <tr key={p.id} className={cx('align-top', !p.enabled && 'opacity-60')}>
                <td className="px-4 py-2 font-mono text-xs text-slate-800">{p.key}</td>
                <td className="px-4 py-2">
                  <Badge tone={TYPE_TONE[p.type] ?? 'gray'}>{p.type}</Badge>
                </td>
                <td className="px-4 py-2 text-xs text-slate-600">
                  {editing?.id === p.id ? (
                    <div className="flex gap-1">
                      <input className={cx(inputCls, 'w-56 py-1 text-xs')} value={editing.text} autoFocus onChange={(e) => setEditing({ id: p.id, text: e.target.value })} />
                      <button className={cx(btnGhost, 'py-1')} onClick={() => patch(p, { description: editing.text }, `Saved ${p.key}`)}>
                        Save
                      </button>
                    </div>
                  ) : (
                    p.description
                  )}
                </td>
                <td className="px-4 py-2">
                  <Chips items={p.roles ?? []} empty="unattached" />
                </td>
                <td className="px-4 py-2">
                  <button
                    onClick={() => patch(p, { enabled: !p.enabled }, `${p.key} ${p.enabled ? 'disabled' : 'enabled'}`)}
                    className={cx('relative inline-flex h-5 w-9 items-center rounded-full transition', p.enabled ? 'bg-indigo-600' : 'bg-slate-300')}
                    title={p.enabled ? 'Disable' : 'Enable'}
                  >
                    <span className={cx('inline-block h-4 w-4 rounded-full bg-white shadow transition', p.enabled ? 'translate-x-4' : 'translate-x-0.5')} />
                  </button>
                </td>
                <td className="whitespace-nowrap px-4 py-2 text-right">
                  <button className={cx(btnGhost, 'mr-1 py-1')} title="Edit description" onClick={() => setEditing({ id: p.id, text: p.description })}>
                    <Pencil className="h-4 w-4" />
                  </button>
                  <button className={cx(btnDanger, 'py-1')} title="Delete" onClick={() => remove(p)}>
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

// ---------------------------------------------------------------- roles & access
function PreviewPanel({ preview }: { preview: Preview | null }) {
  if (!preview) return <Spinner />
  return (
    <div className="space-y-4 text-sm">
      {preview.is_admin && <Badge tone="indigo">admin: full access</Badge>}
      <Section title="Personas">
        <Chips items={preview.personas} tone="indigo" />
      </Section>
      <Section title="Tools">
        <Chips items={preview.tools} tone="green" />
      </Section>
      <Section title="Skills">
        <Chips items={preview.skills} tone="indigo" />
      </Section>
      <Section title="Documents">
        <Chips items={preview.documents} />
      </Section>
      <Section title="Tables">
        {preview.tables.length === 0 ? (
          <span className="text-xs text-slate-400">no tables (deny by default)</span>
        ) : (
          <ul className="space-y-2">
            {preview.tables.map((t) => (
              <li key={t.table} className="rounded-lg bg-slate-50 p-2">
                <div className="font-mono text-xs font-semibold text-slate-800">{t.table}</div>
                <div className="text-xs text-slate-600">columns: {t.columns ? t.columns.join(', ') : 'all'}</div>
                {t.masked.length > 0 && <div className="text-xs text-rose-700">masked: {t.masked.join(', ')}</div>}
                {t.row_filters.length > 0 && <div className="break-all font-mono text-[11px] text-amber-700">rows: {JSON.stringify(t.row_filters)}</div>}
              </li>
            ))}
          </ul>
        )}
      </Section>
      {preview.custom.length > 0 && (
        <Section title="Custom">
          <Chips items={preview.custom} />
        </Section>
      )}
      <div className="text-xs text-slate-400">policy version {preview.version}</div>
    </div>
  )
}

export function RolesAccessTab({ initialRole }: { initialRole?: string }) {
  const [roles, setRoles] = useState<RoleAccess[] | null>(null)
  const [all, setAll] = useState<Perm[]>([])
  const [users, setUsers] = useState<{ id: string; email: string; roles: string[] }[]>([])
  const [sel, setSel] = useState(initialRole ?? '')
  const [pickType, setPickType] = useState<string>('persona')
  const [pickId, setPickId] = useState('')
  const [who, setWho] = useState('') // '' = the selected role, else a user id
  const [preview, setPreview] = useState<Preview | null>(null)
  const [newRole, setNewRole] = useState({ name: '', description: '' })
  const { notify, node } = useToast()

  const load = useCallback(async () => {
    try {
      const [r, p, u] = await Promise.all([
        api<RoleAccess[]>('/api/admin/role-access'),
        api<Perm[]>('/api/admin/permissions'),
        api<{ id: string; email: string; roles: string[] }[]>('/api/admin/users'),
      ])
      setRoles(r)
      setAll(p)
      setUsers(u)
      setSel((s) => s || r.find((x) => x.name !== 'admin')?.name || r[0]?.name || '')
    } catch (e) {
      notify((e as Error).message, true)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => {
    load()
  }, [load])
  useEffect(() => {
    if (initialRole) setSel(initialRole)
  }, [initialRole])

  const role = roles?.find((r) => r.name === sel)
  const loadPreview = useCallback(() => {
    if (!sel && !who) return
    setPreview(null)
    api<Preview>(`/api/admin/access/preview?${who ? `user=${encodeURIComponent(who)}` : `role=${encodeURIComponent(sel)}`}`)
      .then(setPreview)
      .catch((e) => notify((e as Error).message, true))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sel, who])
  useEffect(loadPreview, [loadPreview, roles])

  const grouped = useMemo(() => {
    const g: Record<string, Perm[]> = {}
    for (const p of role?.permissions ?? []) (g[p.type] ??= []).push(p)
    return g
  }, [role])
  const attachable = all.filter((p) => p.type === pickType && !role?.permissions.some((x) => x.id === p.id))

  async function change(p: Perm, attach: boolean) {
    try {
      await api(`/api/admin/roles/${encodeURIComponent(sel)}/permissions/${p.id}`, json(attach ? 'PUT' : 'DELETE'))
      notify(`${attach ? 'Attached' : 'Detached'} ${p.key} ${attach ? 'to' : 'from'} ${sel}. Effective immediately for its users.`)
      setPickId('')
      load()
    } catch (e) {
      notify((e as Error).message, true)
    }
  }

  async function addRole(e: FormEvent) {
    e.preventDefault()
    try {
      const r = await api<RoleAccess>('/api/admin/roles', json('POST', newRole))
      notify(`Role ${r.name} created (no access until you attach permissions)`)
      setNewRole({ name: '', description: '' })
      setSel(r.name)
      load()
    } catch (err) {
      notify((err as Error).message, true)
    }
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[14rem_1fr_20rem]">
      {node}
      <Card className="h-fit p-3">
        <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Roles</div>
        {roles === null && <Spinner />}
        <div className="space-y-1">
          {roles?.map((r) => (
            <button
              key={r.name}
              onClick={() => (setSel(r.name), setWho(''))}
              className={cx('w-full rounded-lg px-3 py-2 text-left text-sm transition', r.name === sel ? 'bg-indigo-50 text-indigo-800 ring-1 ring-indigo-200' : 'hover:bg-slate-50')}
            >
              <div className="font-medium">{r.name}</div>
              <div className="text-xs text-slate-500">
                {r.permissions.length} permissions, {r.users} users
              </div>
            </button>
          ))}
        </div>
        <form onSubmit={addRole} className="mt-3 space-y-2 border-t border-slate-100 pt-3">
          <input className={cx(inputCls, 'py-1.5 text-xs')} placeholder="new role name" value={newRole.name} onChange={(e) => setNewRole({ ...newRole, name: e.target.value })} />
          <input className={cx(inputCls, 'py-1.5 text-xs')} placeholder="description" value={newRole.description} onChange={(e) => setNewRole({ ...newRole, description: e.target.value })} />
          <button className={cx(btnGhost, 'w-full py-1.5')} disabled={!newRole.name.trim()}>
            <Plus className="h-4 w-4" />
            Add role
          </button>
        </form>
      </Card>

      <div className="space-y-4">
        {role && (
          <Card className="p-4">
            <div className="mb-1 text-lg font-semibold text-slate-900">{role.name}</div>
            <p className="mb-4 text-sm text-slate-500">{role.description}</p>
            {role.name === 'admin' && <Alert tone="green">The admin role always has full access; its attached permissions are informational.</Alert>}
            <div className="mb-4 flex flex-wrap items-end gap-2 rounded-lg bg-slate-50 p-3">
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-slate-600">type</span>
                <select className={cx(inputCls, 'w-36 py-1.5')} value={pickType} onChange={(e) => (setPickType(e.target.value), setPickId(''))}>
                  {FEATURE_TYPES.map((t) => (
                    <option key={t}>{t}</option>
                  ))}
                </select>
              </label>
              <label className="block grow">
                <span className="mb-1 block text-xs font-medium text-slate-600">permission</span>
                <select className={cx(inputCls, 'w-full py-1.5')} value={pickId} onChange={(e) => setPickId(e.target.value)}>
                  <option value="">{attachable.length ? 'choose...' : 'nothing left to attach (create one in Permissions)'}</option>
                  {attachable.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.key}
                      {p.enabled ? '' : ' (disabled)'}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className={btnPrimary}
                disabled={!pickId}
                onClick={() => {
                  const p = all.find((x) => String(x.id) === pickId)
                  if (p) change(p, true)
                }}
              >
                <Plus className="h-4 w-4" />
                Attach
              </button>
            </div>
            {role.permissions.length === 0 && <p className="text-sm text-slate-500">No permissions: this role can use nothing (deny by default).</p>}
            {(() => {
              const n = role.permissions.filter((p) => DATA_TYPES.includes(p.type)).length
              return (
                <p className="mb-3 text-xs text-slate-500">
                  Data access ({n} table/column/row/mask grant{n === 1 ? '' : 's'}) is managed in the <span className="font-medium">Data access</span> tab.
                </p>
              )
            })()}
            <div className="space-y-4">
              {FEATURE_TYPES.filter((t) => grouped[t]).map((t) => (
                <Section key={t} title={`${TYPE_LABEL[t]} (${grouped[t].length})`}>
                  <div className="flex flex-wrap gap-1.5">
                    {grouped[t].map((p) => (
                      <span
                        key={p.id}
                        title={p.description}
                        className={cx('inline-flex items-center gap-1 rounded-full bg-white py-0.5 pl-2.5 pr-1 font-mono text-xs ring-1 ring-inset ring-slate-300', !p.enabled && 'line-through opacity-60')}
                      >
                        {permLabel(p)}
                        <button className="rounded-full p-0.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600" title="Detach" onClick={() => change(p, false)}>
                          <X className="h-3 w-3" />
                        </button>
                      </span>
                    ))}
                  </div>
                </Section>
              ))}
            </div>
          </Card>
        )}
      </div>

      <Card className="h-fit p-4">
        <div className="mb-3 flex items-center justify-between">
          <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">Effective access</div>
          <button className={cx(btnGhost, 'py-1')} onClick={loadPreview} title="Refresh">
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>
        <select className={cx(inputCls, 'mb-4 py-1.5 text-xs')} value={who} onChange={(e) => setWho(e.target.value)}>
          <option value="">role: {sel}</option>
          {users.map((u) => (
            <option key={u.id} value={u.id}>
              user: {u.email} ({u.roles.join(', ') || 'no role'})
            </option>
          ))}
        </select>
        <PreviewPanel preview={preview} />
      </Card>
    </div>
  )
}
