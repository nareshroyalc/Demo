import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Code2, EyeOff, LayoutList, Network, RefreshCw } from 'lucide-react'
import { ApiError } from '../api'
import { useAuth } from '../auth'
import { Card, Spinner, btnGhost, cx } from '../components/ui'
import { getJson, graphFromCatalog, normCatalog, normGraph, rebuild, str, type Catalog, type Found, type Graph } from '../components/semantic/data'
import FindTables from '../components/semantic/FindTables'
import GraphView from '../components/semantic/GraphView'
import HeaderStrip from '../components/semantic/HeaderStrip'
import Overview from '../components/semantic/Overview'
import TableList from '../components/semantic/TableList'
import Toast, { type ToastMsg } from '../components/semantic/Toast'
import YamlPanel from '../components/semantic/YamlPanel'

const TABS = [
  { id: 'overview', label: 'Overview', icon: LayoutList },
  { id: 'yaml', label: 'YAML', icon: Code2 },
  { id: 'graph', label: 'Graph', icon: Network },
] as const
type TabId = (typeof TABS)[number]['id']
type LoadErr = { status: number; msg: string } | null

function Empty({ title, children, onRetry }: { title: string; children?: ReactNode; onRetry?: () => void }) {
  return (
    <Card className="grid place-items-center gap-3 px-6 py-16 text-center">
      <div className="grid h-12 w-12 place-items-center rounded-full bg-slate-100 text-slate-500">
        <Network className="h-6 w-6" />
      </div>
      <div className="text-base font-semibold text-slate-900">{title}</div>
      {children && <div className="max-w-md text-sm text-slate-500">{children}</div>}
      {onRetry && (
        <button className={btnGhost} onClick={onRetry}>
          <RefreshCw className="h-4 w-4" /> Retry
        </button>
      )}
    </Card>
  )
}

export default function Semantic() {
  const { user } = useAuth()
  const isAdmin = !!user?.is_admin
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [graph, setGraph] = useState<Graph | null>(null)
  const [err, setErr] = useState<LoadErr>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [tab, setTab] = useState<TabId>('overview')
  const [found, setFound] = useState<Found | null>(null)
  const [toast, setToast] = useState<ToastMsg>(null)
  const [nonce, setNonce] = useState(0)

  const notify = useCallback((msg: string, isErr = false) => setToast({ msg, err: isErr, id: Date.now() }), [])
  const closeToast = useCallback(() => setToast(null), [])

  useEffect(() => {
    let alive = true
    setErr(null)
    ;(async () => {
      try {
        const cat = normCatalog(await getJson('/api/semantic/catalog'))
        if (!alive) return
        setCatalog(cat)
        setSelected((s) => (s && cat.tables.some((t) => t.name === s) ? s : (cat.tables[0]?.name ?? null)))
        try {
          const g = normGraph(await getJson('/api/semantic/graph'))
          if (alive) setGraph(g.nodes.length ? g : graphFromCatalog(cat))
        } catch {
          if (alive) setGraph(graphFromCatalog(cat))
        }
      } catch (e) {
        if (alive) setErr({ status: e instanceof ApiError ? e.status : 0, msg: (e as Error).message })
      }
    })()
    return () => {
      alive = false
    }
  }, [nonce])

  const doRebuild = useCallback(async () => {
    try {
      const r = ((await rebuild()) ?? {}) as Record<string, unknown>
      const neo = r.neo4j == null ? '' : typeof r.neo4j === 'string' ? r.neo4j : 'synced'
      const bits = [r.tables != null && `${str(r.tables)} tables`, neo && `Neo4j: ${neo}`, r.generated_by != null && `by ${str(r.generated_by)}`].filter(Boolean)
      notify(`Semantic layer rebuilt${bits.length ? '\n' + bits.join(' · ') : ''}`)
      setNonce((n) => n + 1)
    } catch (e) {
      notify(`Rebuild failed: ${(e as Error).message}`, true)
    }
  }, [notify])

  const known = useMemo(() => new Set(catalog?.tables.map((t) => t.name) ?? []), [catalog])
  const highlight = useMemo(() => new Set(found?.items.map((i) => i.table) ?? []), [found])
  const table = catalog?.tables.find((t) => t.name === selected) ?? null
  const hiddenCount = catalog?.total_tables != null ? Math.max(0, catalog.total_tables - catalog.tables.length) : 0

  const header = (
    <div>
      <h1 className="text-2xl font-semibold text-slate-900">Semantic layer</h1>
      <p className="mt-1 text-sm text-slate-500">The business meaning behind each table: descriptions, concepts, joins and the ontology the agent uses to write SQL.</p>
    </div>
  )

  if (err) {
    const body =
      err.status === 403 ? (
        <Empty title="No access to the semantic layer">Your role is not allowed to view any semantic layer tables. Ask an admin for a table grant.</Empty>
      ) : err.status === 404 ? (
        <Empty title="Semantic layer not available" onRetry={() => setNonce((n) => n + 1)}>
          The backend does not expose <code className="font-mono">/api/semantic/catalog</code> yet. Restart the API after the semantic layer is installed.
        </Empty>
      ) : err.status === 401 ? (
        <Empty title="Session expired">Please sign in again.</Empty>
      ) : (
        <Empty title="Could not load the semantic layer" onRetry={() => setNonce((n) => n + 1)}>
          {err.msg}
        </Empty>
      )
    return (
      <div className="mx-auto max-w-7xl space-y-6 p-4 md:p-8">
        {header}
        {body}
      </div>
    )
  }

  if (!catalog)
    return (
      <div className="mx-auto max-w-7xl space-y-6 p-4 md:p-8">
        {header}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="h-[62px] animate-pulse rounded-xl border border-slate-200 bg-white" />
          ))}
        </div>
        <div className="flex items-center gap-2 text-sm text-slate-500">
          <Spinner /> Loading semantic layer...
        </div>
      </div>
    )

  return (
    <div className="mx-auto max-w-7xl space-y-6 p-4 md:p-8">
      {header}
      <HeaderStrip catalog={catalog} source={graph?.source ?? null} isAdmin={isAdmin} onRebuild={doRebuild} />

      {(hiddenCount > 0 || (!isAdmin && catalog.tables.length > 0)) && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          <EyeOff className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            You can only see {catalog.tables.length} table{catalog.tables.length === 1 ? '' : 's'}
            {hiddenCount > 0 ? ` of ${catalog.total_tables}; ${hiddenCount} more are hidden by your role's access policy.` : ' that your role is granted. Other tables are hidden by access policy.'}
          </span>
        </div>
      )}

      <FindTables found={found} setFound={setFound} known={known} onSelect={setSelected} onShowGraph={() => setTab('graph')} />

      {catalog.tables.length === 0 ? (
        <Empty title="No tables to show">The semantic layer has no tables visible to your role. {isAdmin && 'Add YAML files and press Rebuild.'}</Empty>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]">
          <TableList tables={catalog.tables} selected={selected} found={highlight} onSelect={setSelected} />
          <Card className="min-w-0">
            <div className="flex gap-1 overflow-x-auto border-b border-slate-200 px-2">
              {TABS.map((t) => (
                <button
                  key={t.id}
                  onClick={() => setTab(t.id)}
                  className={cx(
                    '-mb-px flex items-center gap-2 border-b-2 px-4 py-3 text-sm font-medium whitespace-nowrap transition',
                    tab === t.id ? 'border-indigo-600 text-indigo-700' : 'border-transparent text-slate-500 hover:text-slate-800',
                  )}
                >
                  <t.icon className="h-4 w-4" />
                  {t.label}
                </button>
              ))}
            </div>
            <div className="p-4 md:p-6">
              {tab === 'graph' ? (
                graph ? (
                  <GraphView graph={graph} catalog={catalog} selected={selected} highlight={highlight} joins={found?.joins ?? []} onSelect={setSelected} />
                ) : (
                  <div className="flex items-center gap-2 py-10 text-sm text-slate-500">
                    <Spinner /> Loading graph...
                  </div>
                )
              ) : !table ? (
                <p className="py-10 text-center text-sm text-slate-500">Select a table on the left.</p>
              ) : tab === 'overview' ? (
                <Overview table={table} known={known} onSelect={setSelected} />
              ) : (
                <YamlPanel
                  table={table.name}
                  isAdmin={isAdmin}
                  onSaved={(m) => {
                    notify(m)
                    setNonce((n) => n + 1)
                  }}
                />
              )}
            </div>
          </Card>
        </div>
      )}
      <Toast toast={toast} onClose={closeToast} />
    </div>
  )
}
