import { useState } from 'react'
import { Boxes, Columns3, Network, RefreshCw, Table2, type LucideIcon } from 'lucide-react'
import { Badge, Card, Spinner, btnGhost, btnPrimary, cx, type Tone } from '../ui'
import type { Catalog } from './data'

function Stat({ icon: Icon, label, value, hint }: { icon: LucideIcon; label: string; value: number; hint?: string }) {
  return (
    <Card className="flex items-center gap-3 px-4 py-3">
      <div className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-indigo-50 text-indigo-600">
        <Icon className="h-4 w-4" />
      </div>
      <div className="min-w-0 leading-tight">
        <div className="text-xl font-semibold text-slate-900 tabular-nums">{value.toLocaleString()}</div>
        <div className="truncate text-xs text-slate-500">
          {label}
          {hint && <span className="text-slate-400"> · {hint}</span>}
        </div>
      </div>
    </Card>
  )
}

const SOURCES: Record<string, { tone: Tone; label: string; title: string }> = {
  neo4j: { tone: 'green', label: 'Neo4j', title: 'Graph served from Neo4j' },
  memory: { tone: 'blue', label: 'In-memory', title: 'Neo4j unavailable: graph built in memory from the YAML files' },
  catalog: { tone: 'gray', label: 'From catalog', title: 'Graph endpoint unavailable: derived in the browser from the catalog' },
}

export default function HeaderStrip({
  catalog,
  source,
  isAdmin,
  onRebuild,
}: {
  catalog: Catalog
  source: string | null
  isAdmin: boolean
  onRebuild: () => Promise<void>
}) {
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const columns = catalog.tables.reduce((n, t) => n + t.columns.length, 0)
  const rels = catalog.tables.reduce((n, t) => n + t.relationships.length, 0)
  const src = source ? (SOURCES[source.toLowerCase()] ?? { tone: 'gray' as Tone, label: source, title: source }) : null

  async function run() {
    setBusy(true)
    try {
      await onRebuild()
    } finally {
      setBusy(false)
      setConfirm(false)
    }
  }

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat icon={Table2} label="Tables" value={catalog.tables.length} />
        <Stat icon={Columns3} label="Columns" value={columns} />
        <Stat icon={Network} label="Relationships" value={rels} hint={catalog.ontology.length ? `+${catalog.ontology.length} ontology` : undefined} />
        <Stat icon={Boxes} label="Concepts" value={catalog.concepts.length} />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs text-slate-500">
          Graph source
          {src ? (
            <Badge tone={src.tone} title={src.title}>
              <span className={cx('h-1.5 w-1.5 rounded-full', src.tone === 'green' ? 'bg-emerald-500' : src.tone === 'blue' ? 'bg-sky-500' : 'bg-slate-400')} />
              {src.label}
            </Badge>
          ) : (
            <Spinner className="h-3 w-3" />
          )}
        </div>
        {isAdmin &&
          (confirm ? (
            <div className="flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-sm text-amber-800">
              <span className="hidden sm:inline">Reload all YAML and rebuild the graph?</span>
              <button className={cx(btnPrimary, 'py-1')} onClick={run} disabled={busy}>
                {busy ? <Spinner /> : <RefreshCw className="h-3.5 w-3.5" />}
                {busy ? 'Rebuilding...' : 'Confirm'}
              </button>
              <button className={cx(btnGhost, 'py-1')} onClick={() => setConfirm(false)} disabled={busy}>
                Cancel
              </button>
            </div>
          ) : (
            <button className={btnGhost} onClick={() => setConfirm(true)}>
              <RefreshCw className="h-4 w-4" />
              Rebuild
            </button>
          ))}
      </div>
    </div>
  )
}
