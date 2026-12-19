// Personal access tokens for the Claude Code plugin / MCP clients. Every MCP call made with a token runs as its owner.
import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Check, Copy, KeyRound, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { api, json } from '../api'
import { Alert, Badge, Card, Spinner, btnDanger, btnGhost, btnPrimary, cx, inputCls, type Tone } from './ui'

export type McpToken = {
  id: string
  name: string
  token_prefix: string
  created_at: string | null
  last_used_at: string | null
  expires_at: string | null
  revoked_at: string | null
  status: 'active' | 'expired' | 'revoked'
  user_email?: string
}
type Created = McpToken & { token: string; warning: string }

const fmt = (d: string | null) => (d ? new Date(d).toLocaleString() : '-')
const statusTone: Record<McpToken['status'], Tone> = { active: 'green', expired: 'amber', revoked: 'gray' }
const thCls = 'px-4 py-2 text-left text-xs font-semibold uppercase tracking-wide text-slate-500'

function CopyBox({ text, label }: { text: string; label?: string }) {
  const [done, setDone] = useState(false)
  const copy = () => {
    void navigator.clipboard?.writeText(text).then(() => {
      setDone(true)
      setTimeout(() => setDone(false), 1500)
    })
  }
  return (
    <div>
      {label && <div className="mb-1 text-xs font-medium text-slate-500">{label}</div>}
      <div className="flex items-start gap-2">
        <pre className="flex-1 overflow-x-auto whitespace-pre rounded-md bg-slate-900 px-3 py-2 font-mono text-xs text-slate-100">{text}</pre>
        <button type="button" className={btnGhost} onClick={copy} title="Copy">
          {done ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}
        </button>
      </div>
    </div>
  )
}

function TokenTable({ rows, onRevoke, showUser }: { rows: McpToken[] | null; onRevoke: (t: McpToken) => void; showUser?: boolean }) {
  const cols = ['Name', ...(showUser ? ['User'] : []), 'Token', 'Created', 'Last used', 'Expires', 'Status', '']
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50">
          <tr>
            {cols.map((h, i) => (
              <th key={`${h}-${i}`} className={thCls}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows === null && (
            <tr>
              <td colSpan={cols.length} className="p-4">
                <Spinner />
              </td>
            </tr>
          )}
          {rows?.length === 0 && (
            <tr>
              <td colSpan={cols.length} className="p-4 text-sm text-slate-500">
                No tokens yet.
              </td>
            </tr>
          )}
          {rows?.map((t) => (
            <tr key={t.id}>
              <td className="px-4 py-2 text-slate-900">{t.name}</td>
              {showUser && <td className="px-4 py-2 text-xs text-slate-600">{t.user_email}</td>}
              <td className="px-4 py-2 font-mono text-xs text-slate-600">{t.token_prefix}...</td>
              <td className="whitespace-nowrap px-4 py-2 text-xs text-slate-500">{fmt(t.created_at)}</td>
              <td className="whitespace-nowrap px-4 py-2 text-xs text-slate-500">{fmt(t.last_used_at)}</td>
              <td className="whitespace-nowrap px-4 py-2 text-xs text-slate-500">{t.expires_at ? fmt(t.expires_at) : 'never'}</td>
              <td className="px-4 py-2">
                <Badge tone={statusTone[t.status]}>{t.status}</Badge>
              </td>
              <td className="px-4 py-2 text-right">
                {t.status === 'active' && (
                  <button className={btnDanger} onClick={() => onRevoke(t)} title="Revoke">
                    <Trash2 className="h-4 w-4" />
                    Revoke
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function useTokens(path: string) {
  const [rows, setRows] = useState<McpToken[] | null>(null)
  const [err, setErr] = useState('')
  const load = useCallback(() => {
    setRows(null)
    api<McpToken[]>(path)
      .then(setRows)
      .catch((e) => setErr((e as Error).message))
  }, [path])
  useEffect(() => {
    load()
  }, [load])
  const revoke = (t: McpToken) => {
    if (!window.confirm(`Revoke token "${t.name}" (${t.token_prefix}...)? Clients using it stop working immediately.`)) return
    api(`${path}/${t.id}`, json('DELETE'))
      .then(load)
      .catch((e) => setErr((e as Error).message))
  }
  return { rows, err, setErr, load, revoke }
}

/** "My access" section: create, copy once, list and revoke your own tokens. */
export function MyMcpTokens() {
  const { rows, err, setErr, load, revoke } = useTokens('/api/me/mcp-tokens')
  const [name, setName] = useState('Claude Code')
  const [days, setDays] = useState('90')
  const [busy, setBusy] = useState(false)
  const [created, setCreated] = useState<Created | null>(null)
  const url = `${window.location.origin}/mcp`
  const devPort = ['3010', '5173'].includes(window.location.port)

  const create = (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setErr('')
    api<Created>('/api/me/mcp-tokens', json('POST', { name: name.trim(), expires_in_days: days ? Number(days) : null }))
      .then((t) => {
        setCreated(t)
        load()
      })
      .catch((e2) => setErr((e2 as Error).message))
      .finally(() => setBusy(false))
  }

  return (
    <Card>
      <div className="flex items-center justify-between gap-4 border-b border-slate-200 px-4 py-3">
        <div className="flex items-center gap-2 font-medium text-slate-900">
          <KeyRound className="h-4 w-4 text-slate-500" />
          Access tokens for Claude Code / MCP
        </div>
        <button className={btnGhost} onClick={load} title="Refresh">
          <RefreshCw className="h-4 w-4" />
        </button>
      </div>
      <div className="space-y-4 p-4">
        <p className="text-sm text-slate-600">
          A token lets the Insight Hub plugin for Claude Code (or any MCP client) call the tools at <span className="font-mono">{url}</span>. Every call runs
          as <b>you</b>, with exactly your access shown above. Treat it like a password.
        </p>
        <form onSubmit={create} className="flex flex-wrap items-end gap-3">
          <label className="text-sm">
            <span className="mb-1 block text-xs font-medium text-slate-500">Name</span>
            <input className={cx(inputCls, 'w-56')} value={name} maxLength={100} required onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="text-sm">
            <span className="mb-1 block text-xs font-medium text-slate-500">Expires</span>
            <select className={cx(inputCls, 'w-40')} value={days} onChange={(e) => setDays(e.target.value)}>
              <option value="7">in 7 days</option>
              <option value="30">in 30 days</option>
              <option value="90">in 90 days</option>
              <option value="365">in 1 year</option>
              <option value="">never</option>
            </select>
          </label>
          <button className={btnPrimary} disabled={busy || !name.trim()}>
            <Plus className="h-4 w-4" />
            Create token
          </button>
        </form>
        {err && <Alert>{err}</Alert>}
        {created && (
          <div className="space-y-3 rounded-lg border border-amber-300 bg-amber-50 p-4">
            <div className="text-sm font-medium text-amber-900">{created.warning}</div>
            <CopyBox text={created.token} label="Your new token" />
            <CopyBox
              label="PowerShell"
              text={`$env:INSIGHT_HUB_URL = "${url}"\n$env:INSIGHT_HUB_TOKEN = "${created.token}"\nclaude --plugin-dir plugins/insight-hub`}
            />
            <CopyBox label="bash / zsh" text={`export INSIGHT_HUB_URL="${url}"\nexport INSIGHT_HUB_TOKEN="${created.token}"\nclaude --plugin-dir plugins/insight-hub`} />
            {devPort && (
              <p className="text-xs text-amber-800">
                You are on the Vite dev server: point INSIGHT_HUB_URL at the backend instead, e.g. http://127.0.0.1:8011/mcp.
              </p>
            )}
            <button className={btnGhost} onClick={() => setCreated(null)}>
              I have copied it
            </button>
          </div>
        )}
        <TokenTable rows={rows} onRevoke={revoke} />
      </div>
    </Card>
  )
}

/** Admin tab: every user's tokens (no secrets), revoke any. */
export function AdminMcpTokensTab() {
  const { rows, err, load, revoke } = useTokens('/api/admin/mcp-tokens')
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm text-slate-500">Personal MCP tokens of all users. Each one acts as its owner; revoking takes effect on the next call.</p>
        <button className={btnGhost} onClick={load}>
          <RefreshCw className="h-4 w-4" />
          Refresh
        </button>
      </div>
      {err && <Alert>{err}</Alert>}
      <Card>
        <TokenTable rows={rows} onRevoke={revoke} showUser />
      </Card>
    </div>
  )
}
