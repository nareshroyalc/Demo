// Level 2 of access control: which DATA a role can see (table, columns, rows, masks), plus a SQL tester.
import { useCallback, useEffect, useState } from 'react'
import { Ban, CheckCircle2, Database, EyeOff, Play, Plus, RotateCcw, Save, Trash2 } from 'lucide-react'
import { api, json } from '../api'
import { Alert, Badge, Card, Spinner, btnDanger, btnGhost, btnPrimary, cx, inputCls } from '../components/ui'

type RowFilter = { id?: number; key?: string; column: string; values?: unknown[] | null; via_table?: string | null; via_column?: string | null }
type TablePolicy = {
  table: string
  columns: string[]
  access: boolean
  all_columns: boolean
  granted_columns: string[]
  masks: string[]
  row_filters: RowFilter[]
  disabled: string[]
}
type DataAccess = { role: string; is_admin: boolean; version: number; tables: TablePolicy[] }
type TestResult = {
  allowed: boolean
  error?: string
  explanation?: string[]
  rewritten_sql: string | null
  info?: { tables: string[]; masked: string[]; filtered: string[] }
  columns?: string[]
  rows?: unknown[][]
  truncated?: boolean
  subject: { roles: string[]; email?: string; role?: string }
}
type FilterDraft = { mode: 'values' | 'via'; column: string; values: string; via_table: string; via_column: string }

const EXAMPLE_SQL =
  'SELECT o.order_id, o.status, c.name, c.region\nFROM orders o JOIN customers c ON c.customer_id = o.customer_id\nORDER BY o.order_id LIMIT 10'

const toDraft = (f: RowFilter): FilterDraft => ({
  mode: f.via_table ? 'via' : 'values',
  column: f.column,
  values: (f.values ?? []).map(String).join(', '),
  via_table: f.via_table ?? '',
  via_column: f.via_column ?? '',
})
const parseValues = (s: string) =>
  s
    .split(',')
    .map((v) => v.trim())
    .filter(Boolean)
    .map((v) => (/^-?\d+(\.\d+)?$/.test(v) ? Number(v) : v))

function TableRow({ role, p, allCols, onSaved, onError }: {
  role: string
  p: TablePolicy
  allCols: Record<string, string[]>
  onSaved: (t: TablePolicy, msg: string) => void
  onError: (m: string) => void
}) {
  const init = () => ({
    access: p.access,
    cols: new Set(p.all_columns ? [] : p.granted_columns),
    masks: new Set(p.masks),
    filters: p.row_filters.map(toDraft),
  })
  const [d, setD] = useState(init)
  const [busy, setBusy] = useState(false)
  const dirty =
    d.access !== p.access ||
    JSON.stringify([...d.cols].sort()) !== JSON.stringify(p.all_columns ? [] : p.granted_columns) ||
    JSON.stringify([...d.masks].sort()) !== JSON.stringify(p.masks) ||
    JSON.stringify(d.filters) !== JSON.stringify(p.row_filters.map(toDraft))

  const toggle = (k: 'cols' | 'masks', c: string) =>
    setD((x) => {
      const s = new Set(x[k])
      if (s.has(c)) s.delete(c)
      else s.add(c)
      return { ...x, [k]: s }
    })
  const setFilter = (i: number, patch: Partial<FilterDraft>) =>
    setD((x) => ({ ...x, filters: x.filters.map((f, j) => (j === i ? { ...f, ...patch } : f)) }))

  async function save() {
    setBusy(true)
    try {
      const body = {
        access: d.access,
        columns: [...d.cols],
        masks: [...d.masks],
        row_filters: d.filters.map((f) =>
          f.mode === 'via' ? { column: f.column, via_table: f.via_table, via_column: f.via_column } : { column: f.column, values: parseValues(f.values) },
        ),
      }
      const r = await api<TablePolicy & { added: string[]; removed: string[] }>(
        `/api/admin/data-access/${encodeURIComponent(role)}/${encodeURIComponent(p.table)}`,
        json('PUT', body),
      )
      const n = r.added.length + r.removed.length
      onSaved(r, n ? `Saved ${p.table} for ${role}: ${r.added.length} granted, ${r.removed.length} revoked. Effective immediately.` : 'No changes.')
    } catch (e) {
      onError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={cx('rounded-lg border p-3', d.access ? 'border-emerald-200 bg-white' : 'border-slate-200 bg-slate-50/60')}>
      <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-sm font-medium text-slate-900">
          <input type="checkbox" className="h-4 w-4 accent-indigo-600" checked={d.access} onChange={(e) => setD({ ...d, access: e.target.checked })} />
          <Database className="h-4 w-4 text-slate-500" />
          <span className="font-mono">{p.table}</span>
        </label>
        {d.access ? (
          <Badge tone="green">
            <CheckCircle2 className="h-3 w-3" />
            {d.cols.size ? `${d.cols.size} of ${p.columns.length} columns` : 'all columns'}
            {d.filters.length ? ', filtered rows' : ', all rows'}
          </Badge>
        ) : (
          <Badge tone="gray">
            <Ban className="h-3 w-3" />
            denied by default
          </Badge>
        )}
        {d.masks.size > 0 && d.access && (
          <Badge tone="amber">
            <EyeOff className="h-3 w-3" />
            {d.masks.size} masked
          </Badge>
        )}
        {p.disabled.length > 0 && <Badge tone="red" title={p.disabled.join('\n')}>{p.disabled.length} disabled permission(s)</Badge>}
        <div className="ml-auto flex gap-2">
          {dirty && (
            <button className={cx(btnGhost, 'py-1')} onClick={() => setD(init())} title="Discard changes">
              <RotateCcw className="h-3.5 w-3.5" />
            </button>
          )}
          <button className={cx(btnPrimary, 'py-1')} disabled={!dirty || busy} onClick={save}>
            {busy ? <Spinner className="h-3.5 w-3.5" /> : <Save className="h-3.5 w-3.5" />}
            Save
          </button>
        </div>
      </div>

      {d.access && (
        <div className="mt-3">
          <div className="mb-1 text-xs text-slate-500">Columns (tick to grant only those; none ticked = all columns). The eye masks a column as ***MASKED***.</div>
          <div className="flex flex-wrap gap-1.5">
            {p.columns.map((c) => {
              const visible = d.cols.size === 0 || d.cols.has(c)
              return (
                <span key={c} className={cx('inline-flex items-center gap-1.5 rounded-full py-0.5 pl-2 pr-1 font-mono text-xs ring-1 ring-inset', visible ? 'bg-white ring-slate-300' : 'bg-slate-100 text-slate-400 ring-slate-200')}>
                  <input type="checkbox" className="h-3 w-3 accent-indigo-600" checked={d.cols.has(c)} onChange={() => toggle('cols', c)} />
                  {c}
                  <button
                    title={d.masks.has(c) ? 'Masked: click to unmask' : 'Mask this column'}
                    onClick={() => toggle('masks', c)}
                    className={cx('rounded-full p-0.5', d.masks.has(c) ? 'bg-amber-100 text-amber-700' : 'text-slate-400 hover:bg-slate-100')}
                  >
                    <EyeOff className="h-3 w-3" />
                  </button>
                </span>
              )
            })}
          </div>
        </div>
      )}

      <div className="mt-3 space-y-2">
        {(d.access || d.filters.length > 0) && (
          <div className="text-xs text-slate-500">
            Row filters (all must match). Values may use <span className="font-mono">$user.region</span>.
            {!d.access && ' Without access these still apply when another table filters "via" this one.'}
          </div>
        )}
        {d.filters.map((f, i) => (
          <div key={i} className="flex flex-wrap items-center gap-2 rounded-lg bg-slate-50 p-2 text-xs">
            <select className={cx(inputCls, 'w-36 py-1 text-xs')} value={f.column} onChange={(e) => setFilter(i, { column: e.target.value })}>
              {p.columns.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
            <select className={cx(inputCls, 'w-40 py-1 text-xs')} value={f.mode} onChange={(e) => setFilter(i, { mode: e.target.value as FilterDraft['mode'] })}>
              <option value="values">is one of</option>
              <option value="via">via parent table</option>
            </select>
            {f.mode === 'values' ? (
              <input className={cx(inputCls, 'w-56 py-1 text-xs')} placeholder="East, West or $user.region" value={f.values} onChange={(e) => setFilter(i, { values: e.target.value })} />
            ) : (
              <>
                <select className={cx(inputCls, 'w-36 py-1 text-xs')} value={f.via_table} onChange={(e) => setFilter(i, { via_table: e.target.value, via_column: '' })}>
                  <option value="">parent table...</option>
                  {Object.keys(allCols)
                    .filter((t) => t !== p.table)
                    .map((t) => (
                      <option key={t}>{t}</option>
                    ))}
                </select>
                <select className={cx(inputCls, 'w-36 py-1 text-xs')} value={f.via_column} onChange={(e) => setFilter(i, { via_column: e.target.value })}>
                  <option value="">column...</option>
                  {(allCols[f.via_table] ?? []).map((c) => (
                    <option key={c}>{c}</option>
                  ))}
                </select>
                <span className="text-slate-500">(rows whose key is visible in the parent, with its own filters)</span>
              </>
            )}
            <button className={cx(btnDanger, 'ml-auto py-1')} title="Remove filter" onClick={() => setD({ ...d, filters: d.filters.filter((_, j) => j !== i) })}>
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
        {d.access && (
          <button
            className={cx(btnGhost, 'py-1 text-xs')}
            onClick={() => setD({ ...d, filters: [...d.filters, { mode: 'values', column: p.columns.includes('region') ? 'region' : p.columns[0], values: '', via_table: '', via_column: '' }] })}
          >
            <Plus className="h-3.5 w-3.5" />
            Add row filter
          </button>
        )}
      </div>
    </div>
  )
}

function Tester({ roles, users, role }: { roles: string[]; users: { id: string; email: string; roles: string[] }[]; role: string }) {
  const [who, setWho] = useState('') // '' = the selected role, 'role:x' or 'user:id'
  const [sql, setSql] = useState(EXAMPLE_SQL)
  const [res, setRes] = useState<TestResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  async function run() {
    setBusy(true)
    setErr('')
    try {
      const subject = who.startsWith('user:') ? { user: who.slice(5) } : { role: who ? who.slice(5) : role }
      setRes(await api<TestResult>('/api/admin/access/test-sql', json('POST', { ...subject, sql })))
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card className="p-4">
      <div className="mb-1 text-lg font-semibold text-slate-900">Data access tester</div>
      <p className="mb-3 text-sm text-slate-500">Runs a read-only SELECT through the same guard as the agent's run_sql and shows how it was rewritten. Never writes.</p>
      <div className="grid gap-3 md:grid-cols-[260px_1fr]">
        <div className="space-y-2">
          <select className={cx(inputCls, 'py-1.5 text-xs')} value={who} onChange={(e) => setWho(e.target.value)}>
            <option value="">role: {role} (selected)</option>
            {roles
              .filter((r) => r !== role)
              .map((r) => (
                <option key={r} value={`role:${r}`}>
                  role: {r}
                </option>
              ))}
            {users.map((u) => (
              <option key={u.id} value={`user:${u.id}`}>
                user: {u.email} ({u.roles.join(', ') || 'no role'})
              </option>
            ))}
          </select>
          <button className={cx(btnPrimary, 'w-full')} disabled={busy || !sql.trim()} onClick={run}>
            {busy ? <Spinner className="h-4 w-4" /> : <Play className="h-4 w-4" />}
            Run as this subject
          </button>
          <p className="text-xs text-slate-500">A role alone has no user attributes, so $user.region filters match nothing; pick a user to see them applied.</p>
        </div>
        <textarea className={cx(inputCls, 'h-28 font-mono text-xs')} value={sql} onChange={(e) => setSql(e.target.value)} spellCheck={false} />
      </div>
      {err && <div className="mt-3"><Alert>{err}</Alert></div>}
      {res && (
        <div className="mt-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            {res.allowed ? <Badge tone="green"><CheckCircle2 className="h-3 w-3" />Allowed</Badge> : <Badge tone="red"><Ban className="h-3 w-3" />Denied</Badge>}
            <span className="text-slate-500">as {res.subject.email ?? `role ${res.subject.role}`} (roles: {res.subject.roles.join(', ') || 'none'})</span>
            {res.info?.filtered.length ? <Badge tone="blue">row-filtered: {res.info.filtered.join(', ')}</Badge> : null}
            {res.info?.masked.length ? <Badge tone="amber"><EyeOff className="h-3 w-3" />masked: {res.info.masked.join(', ')}</Badge> : null}
          </div>
          {!res.allowed && (
            <div className="rounded-lg bg-rose-50 p-3 text-sm text-rose-800 ring-1 ring-rose-200">
              <div className="font-medium">{res.error}</div>
              {res.explanation && res.explanation.length > 0 && (
                <ul className="mt-1 list-disc pl-5 text-xs">
                  {res.explanation.map((x) => (
                    <li key={x}>{x}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {res.rewritten_sql && (
            <div>
              <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Rewritten SQL (what actually runs)</div>
              <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-900 p-3 font-mono text-[11px] text-slate-100">{res.rewritten_sql}</pre>
            </div>
          )}
          {res.allowed && res.columns && (
            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50 text-left font-semibold text-slate-500">
                  <tr>
                    {res.columns.map((c) => (
                      <th key={c} className="whitespace-nowrap px-3 py-2 font-mono">{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(res.rows ?? []).map((r, i) => (
                    <tr key={i}>
                      {r.map((v, j) => (
                        <td key={j} className={cx('whitespace-nowrap px-3 py-1.5 font-mono', v === '***MASKED***' && 'text-amber-700')}>{v == null ? '' : String(v)}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="bg-slate-50 px-3 py-1.5 text-[11px] text-slate-500">{res.rows?.length ?? 0} row(s){res.truncated ? ' (first 20 shown)' : ''}</div>
            </div>
          )}
        </div>
      )}
    </Card>
  )
}

export function DataAccessTab() {
  const [roles, setRoles] = useState<string[]>([])
  const [users, setUsers] = useState<{ id: string; email: string; roles: string[] }[]>([])
  const [role, setRole] = useState('')
  const [data, setData] = useState<DataAccess | null>(null)
  const [msg, setMsg] = useState<{ text: string; err?: boolean } | null>(null)

  useEffect(() => {
    Promise.all([api<{ name: string }[]>('/api/admin/role-access'), api<{ id: string; email: string; roles: string[] }[]>('/api/admin/users')])
      .then(([r, u]) => {
        setRoles(r.map((x) => x.name))
        setUsers(u)
        setRole((cur) => cur || r.find((x) => x.name !== 'admin')?.name || r[0]?.name || '')
      })
      .catch((e) => setMsg({ text: (e as Error).message, err: true }))
  }, [])

  const load = useCallback(() => {
    if (!role) return
    setData(null)
    api<DataAccess>(`/api/admin/data-access?role=${encodeURIComponent(role)}`)
      .then(setData)
      .catch((e) => setMsg({ text: (e as Error).message, err: true }))
  }, [role])
  useEffect(() => {
    load()
  }, [load])

  const allCols = Object.fromEntries((data?.tables ?? []).map((t) => [t.table, t.columns]))
  const granted = data?.tables.filter((t) => t.access).length ?? 0

  return (
    <div className="space-y-4">
      <Card className="p-4">
        <div className="flex flex-wrap items-end gap-4">
          <div>
            <div className="text-lg font-semibold text-slate-900">Data access</div>
            <p className="text-sm text-slate-500">What data a role can see: tables, columns, rows and masks. Anything without a grant is denied by default.</p>
          </div>
          <label className="ml-auto block">
            <span className="mb-1 block text-xs font-medium text-slate-600">role</span>
            <select className={cx(inputCls, 'w-56 py-1.5')} value={role} onChange={(e) => setRole(e.target.value)}>
              {roles.map((r) => (
                <option key={r}>{r}</option>
              ))}
            </select>
          </label>
        </div>
        {msg && (
          <div className="mt-3">
            <Alert tone={msg.err ? 'red' : 'green'}>{msg.text}</Alert>
          </div>
        )}
        {data?.is_admin && (
          <div className="mt-3">
            <Alert tone="green">The admin role always sees every table, column and row; grants below are informational.</Alert>
          </div>
        )}
        {data === null ? (
          <div className="mt-4"><Spinner /></div>
        ) : (
          <>
            <div className="mt-3 text-xs text-slate-500">
              {granted} of {data.tables.length} tables granted to <span className="font-mono">{role}</span>.
            </div>
            <div className="mt-3 space-y-2">
              {data.tables.map((t) => (
                <TableRow
                  key={`${role}:${t.table}:${JSON.stringify(t)}`}
                  role={role}
                  p={t}
                  allCols={allCols}
                  onSaved={(np, text) => {
                    setData((cur) => (cur ? { ...cur, tables: cur.tables.map((x) => (x.table === np.table ? np : x)) } : cur))
                    setMsg({ text })
                  }}
                  onError={(text) => setMsg({ text, err: true })}
                />
              ))}
            </div>
          </>
        )}
      </Card>
      {role && <Tester roles={roles} users={users} role={role} />}
    </div>
  )
}
