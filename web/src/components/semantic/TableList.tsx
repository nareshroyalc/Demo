import { useState } from 'react'
import { Search, Table2 } from 'lucide-react'
import { Badge, Card, cx, inputCls } from '../ui'
import type { SemTable } from './data'

export const fmtRows = (n: number | null) =>
  n == null ? '' : n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 10_000 ? `${Math.round(n / 1000)}k` : n.toLocaleString()

export default function TableList({
  tables,
  selected,
  found,
  onSelect,
}: {
  tables: SemTable[]
  selected: string | null
  found: Set<string>
  onSelect: (t: string) => void
}) {
  const [q, setQ] = useState('')
  const needle = q.trim().toLowerCase()
  const shown = needle
    ? tables.filter((t) => [t.name, t.description, t.concept ?? '', ...t.synonyms].some((s) => s.toLowerCase().includes(needle)))
    : tables

  return (
    <Card className="flex max-h-[22rem] flex-col overflow-hidden lg:max-h-[calc(100vh-12rem)]">
      <div className="border-b border-slate-200 p-3">
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input className={cx(inputCls, 'pl-9')} placeholder="Filter tables, synonyms..." value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      <ul className="min-h-0 flex-1 divide-y divide-slate-100 overflow-auto">
        {shown.length === 0 && <li className="px-4 py-6 text-center text-sm text-slate-500">No tables match "{q}".</li>}
        {shown.map((t) => (
          <li key={t.name}>
            <button
              onClick={() => onSelect(t.name)}
              className={cx(
                'w-full border-l-2 px-4 py-3 text-left transition',
                selected === t.name ? 'border-indigo-600 bg-indigo-50/60' : 'border-transparent hover:bg-slate-50',
              )}
            >
              <div className="flex items-center gap-2">
                <Table2 className={cx('h-4 w-4 shrink-0', selected === t.name ? 'text-indigo-600' : 'text-slate-400')} />
                <span className="truncate font-mono text-sm font-medium text-slate-900">{t.name}</span>
                {found.has(t.name) && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-indigo-500" title="Relevant to your question" />}
                <span className="ml-auto shrink-0 text-xs text-slate-400 tabular-nums">{fmtRows(t.row_count)}</span>
              </div>
              <div className="mt-1 flex items-center gap-2 pl-6">
                {t.concept && <Badge tone="amber">{t.concept}</Badge>}
                <span className="truncate text-xs text-slate-500">{t.description}</span>
              </div>
            </button>
          </li>
        ))}
      </ul>
    </Card>
  )
}
