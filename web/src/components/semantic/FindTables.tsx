import { useState, type FormEvent } from 'react'
import { ArrowRight, Network, Search, Sparkles, X } from 'lucide-react'
import { ApiError } from '../../api'
import { Alert, Badge, Card, Spinner, btnGhost, btnPrimary, cx, inputCls, type Tone } from '../ui'
import { getJson, normFound, type Found } from './data'

const EXAMPLES = ['which deliveries missed SLA', 'top customers by revenue', 'open support tickets by priority']

const reasonTone = (r: string): Tone => (/join|path|bridge/i.test(r) ? 'blue' : /semantic|vector|embed/i.test(r) ? 'indigo' : /synonym|keyword|name/i.test(r) ? 'green' : 'gray')

export default function FindTables({
  found,
  setFound,
  known,
  onSelect,
  onShowGraph,
}: {
  found: Found | null
  setFound: (f: Found | null) => void
  known: Set<string>
  onSelect: (t: string) => void
  onShowGraph: () => void
}) {
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  async function run(question: string) {
    const text = question.trim()
    if (!text) return
    setQ(text)
    setBusy(true)
    setErr(null)
    try {
      setFound(normFound(text, await getJson(`/api/semantic/tables?q=${encodeURIComponent(text)}`)))
    } catch (e) {
      const s = e instanceof ApiError ? e.status : 0
      setErr(s === 404 ? 'Table search endpoint is not available on this backend yet.' : (e as Error).message)
      setFound(null)
    } finally {
      setBusy(false)
    }
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    run(q)
  }

  const max = Math.max(1, ...(found?.items.map((i) => i.score) ?? [1]))
  const scale = max <= 1 ? 1 : max // scores may be 0..1 or arbitrary; normalise for the bar

  return (
    <Card className="p-4 md:p-5">
      <form onSubmit={submit} className="flex flex-col gap-2 sm:flex-row">
        <div className="relative flex-1">
          <Sparkles className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-indigo-500" />
          <input className={cx(inputCls, 'pl-9')} placeholder="Find relevant tables: ask a question in plain English..." value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div className="flex gap-2">
          <button type="submit" className={cx(btnPrimary, 'flex-1 sm:flex-none')} disabled={busy || !q.trim()}>
            {busy ? <Spinner /> : <Search className="h-4 w-4" />} Find tables
          </button>
          {found && (
            <button
              type="button"
              className={btnGhost}
              title="Clear"
              onClick={() => {
                setFound(null)
                setQ('')
              }}
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>
      </form>
      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
        <span className="text-slate-500">Try:</span>
        {EXAMPLES.map((ex) => (
          <button
            key={ex}
            onClick={() => run(ex)}
            disabled={busy}
            className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-slate-600 transition hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700"
          >
            {ex}
          </button>
        ))}
      </div>

      {err && (
        <div className="mt-3">
          <Alert>{err}</Alert>
        </div>
      )}

      {found && (
        <div className="mt-4 border-t border-slate-100 pt-4">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <span className="text-sm text-slate-600">
              {found.items.length} table{found.items.length === 1 ? '' : 's'} for <span className="font-medium text-slate-900">"{found.question}"</span>
            </span>
            {found.items.length > 1 && (
              <button onClick={onShowGraph} className="ml-auto inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:underline">
                <Network className="h-3.5 w-3.5" /> Show join path in graph
              </button>
            )}
          </div>
          {found.items.length === 0 ? (
            <p className="text-sm text-slate-500">No visible table looks relevant. Try other words, or your role may not see the tables needed.</p>
          ) : (
            <ul className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
              {found.items.map((it) => {
                const pct = Math.max(4, Math.min(100, (it.score / scale) * 100))
                return (
                  <li key={it.table} className="rounded-lg border border-slate-200 bg-white p-3">
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => onSelect(it.table)}
                        disabled={!known.has(it.table)}
                        className="inline-flex items-center gap-1 font-mono text-sm font-semibold text-slate-900 hover:text-indigo-600 disabled:hover:text-slate-900"
                      >
                        {it.table}
                        {known.has(it.table) && <ArrowRight className="h-3.5 w-3.5" />}
                      </button>
                      {it.reason && <Badge tone={reasonTone(it.reason)}>{it.reason}</Badge>}
                      <span className="ml-auto text-xs text-slate-500 tabular-nums">{it.score.toFixed(it.score <= 1 ? 2 : 1)}</span>
                    </div>
                    <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100">
                      <div className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-sky-400" style={{ width: `${pct}%` }} />
                    </div>
                    {it.join_keys.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {it.join_keys.map((j) => (
                          <code key={j} className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] break-all text-slate-700">
                            {j}
                          </code>
                        ))}
                      </div>
                    )}
                  </li>
                )
              })}
            </ul>
          )}
          {(found.note || found.phrases.length > 0 || found.graph) && (
            <div className="mt-3 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
              {found.note && <span className="text-amber-700">{found.note}</span>}
              {found.phrases.map((p) => (
                <Badge key={p} tone="amber">
                  {p}
                </Badge>
              ))}
              {found.graph && <span className="ml-auto">path via {found.graph === 'neo4j' ? 'Neo4j' : 'in-memory graph'}{found.retrieval && ` · ${found.retrieval} retrieval`}</span>}
            </div>
          )}
          {found.joins.length > 0 && (
            <div className="mt-3 flex flex-wrap items-center gap-1.5 text-xs">
              <span className="text-slate-500">Join path:</span>
              {found.joins.map((j) => (
                <code key={j} className="rounded bg-indigo-50 px-1.5 py-0.5 text-indigo-700">
                  {j}
                </code>
              ))}
            </div>
          )}
        </div>
      )}
    </Card>
  )
}
