// "My access": what the signed-in user can do (roles, personas, skills, tools, documents) and which data they can see.
import { useEffect, useState, type ReactNode } from 'react'
import { Ban, Database, EyeOff, Filter, KeyRound, RefreshCw } from 'lucide-react'
import { api } from '../api'
import { Alert, Badge, Card, Spinner, btnGhost, cx, type Tone } from '../components/ui'
import { MyMcpTokens } from '../components/McpTokens'

type MyTable = { table: string; access: 'all rows' | 'filtered'; filters: string[]; columns: string[]; all_columns: boolean; masked: string[] }
type MyAccessResp = {
  user: { email: string; full_name?: string; attributes: Record<string, unknown> }
  roles: string[]
  is_admin: boolean
  personas: { id: string; name: string }[]
  skills: string[]
  tools: string[]
  documents: string[]
  tables: MyTable[]
  hidden_tables: number
}

function Chips({ items, tone = 'gray', empty }: { items: string[]; tone?: Tone; empty: string }) {
  if (!items.length) return <span className="text-sm text-slate-400">{empty}</span>
  return (
    <div className="flex flex-wrap gap-1.5">
      {items.map((x) => (
        <Badge key={x} tone={tone}>
          {x}
        </Badge>
      ))}
    </div>
  )
}

function Box({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Card className="p-4">
      <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</div>
      {children}
    </Card>
  )
}

export default function MyAccess() {
  const [data, setData] = useState<MyAccessResp | null>(null)
  const [err, setErr] = useState('')
  const [nonce, setNonce] = useState(0)

  useEffect(() => {
    let live = true
    setData(null)
    api<MyAccessResp>('/api/me/access')
      .then((d) => live && setData(d))
      .catch((e) => live && setErr((e as Error).message))
    return () => {
      live = false
    }
  }, [nonce])

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-4 md:p-8">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold text-slate-900">
            <KeyRound className="h-6 w-6 text-indigo-600" />
            My access
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            What you can use in Insight Hub and which data you can see. Access is granted through your roles; ask an admin if you need more.
          </p>
        </div>
        <button className={btnGhost} onClick={() => setNonce((n) => n + 1)} title="Refresh">
          <RefreshCw className="h-4 w-4" />
        </button>
      </div>
      {err && <Alert>{err}</Alert>}
      {!data && !err && <Spinner />}
      {data && (
        <>
          {data.is_admin && <Alert tone="green">You are an administrator: you can see every table, column and row.</Alert>}
          <div className="grid gap-4 md:grid-cols-3">
            <Box title="Signed in as">
              <div className="text-sm font-medium text-slate-900">{data.user.full_name || data.user.email}</div>
              <div className="text-xs text-slate-500">{data.user.email}</div>
              {Object.keys(data.user.attributes).length > 0 && (
                <div className="mt-2 text-xs text-slate-500">
                  {Object.entries(data.user.attributes).map(([k, v]) => (
                    <div key={k}>
                      {k}: <span className="font-medium text-slate-700">{String(v)}</span>
                    </div>
                  ))}
                </div>
              )}
            </Box>
            <Box title="Roles">
              <Chips items={data.roles} tone="indigo" empty="no role" />
            </Box>
            <Box title="Personas you can use">
              <Chips items={data.personas.map((p) => p.name)} tone="indigo" empty="none" />
            </Box>
            <Box title="Skills">
              <Chips items={data.skills} empty="none" />
            </Box>
            <Box title="Tools">
              <Chips items={data.tools} tone="green" empty="none" />
            </Box>
            <Box title="Documents">
              <Chips items={data.documents} empty="no document classes" />
            </Box>
          </div>

          <Card className="overflow-hidden">
            <div className="border-b border-slate-200 px-4 py-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                <Database className="h-4 w-4 text-slate-500" />
                Data you can see
              </div>
              <p className="text-xs text-slate-500">The assistant and every data page apply exactly these limits.</p>
            </div>
            {data.tables.length === 0 ? (
              <p className="p-4 text-sm text-slate-500">You cannot see any database tables.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-4 py-3">Table</th>
                      <th className="px-4 py-3">Rows</th>
                      <th className="px-4 py-3">Columns</th>
                      <th className="px-4 py-3">Hidden values</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {data.tables.map((t) => (
                      <tr key={t.table} className="align-top">
                        <td className="px-4 py-3 font-mono text-slate-900">{t.table}</td>
                        <td className="px-4 py-3">
                          {t.access === 'all rows' ? (
                            <Badge tone="green">all rows</Badge>
                          ) : (
                            <div className="space-y-1">
                              <Badge tone="blue">
                                <Filter className="h-3 w-3" />
                                filtered
                              </Badge>
                              {t.filters.map((f) => (
                                <div key={f} className="text-xs text-slate-600">
                                  {f}
                                </div>
                              ))}
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3">
                          <div className="mb-1 text-xs text-slate-500">{t.all_columns ? 'all columns' : `${t.columns.length} columns`}</div>
                          <div className="flex flex-wrap gap-1">
                            {t.columns.map((c) => (
                              <span key={c} className={cx('rounded px-1.5 py-0.5 font-mono text-[11px]', t.masked.includes(c) ? 'bg-amber-50 text-amber-800' : 'bg-slate-100 text-slate-700')}>
                                {c}
                              </span>
                            ))}
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          {t.masked.length ? (
                            <div className="space-y-1">
                              {t.masked.map((c) => (
                                <div key={c} className="flex items-center gap-1 text-xs text-amber-800">
                                  <EyeOff className="h-3 w-3" />
                                  <span className="font-mono">{c}</span>: shown as ***MASKED***
                                </div>
                              ))}
                            </div>
                          ) : (
                            <span className="text-xs text-slate-400">none</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {data.hidden_tables > 0 && (
              <div className="flex items-center gap-2 border-t border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-600">
                <Ban className="h-3.5 w-3.5 text-slate-400" />
                {data.hidden_tables} other table{data.hidden_tables === 1 ? ' is' : 's are'} not available to you. Ask an admin if your work needs more data.
              </div>
            )}
          </Card>
          <MyMcpTokens />
        </>
      )}
    </div>
  )
}
