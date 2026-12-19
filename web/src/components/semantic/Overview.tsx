import { ArrowRight, KeyRound, Link2, ShieldAlert } from 'lucide-react'
import { Badge } from '../ui'
import type { SemTable } from './data'
import { fmtRows } from './TableList'

const th = 'whitespace-nowrap px-3 py-2.5'

export default function Overview({ table, onSelect, known }: { table: SemTable; onSelect: (t: string) => void; known: Set<string> }) {
  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="font-mono text-lg font-semibold text-slate-900">{table.name}</h2>
          {table.concept && <Badge tone="amber">concept: {table.concept}</Badge>}
          {table.row_count != null && <Badge>{fmtRows(table.row_count)} rows</Badge>}
          {table.primary_key.length > 0 && (
            <Badge tone="indigo">
              <KeyRound className="h-3 w-3" />
              {table.primary_key.join(', ')}
            </Badge>
          )}
        </div>
        <p className="text-sm leading-relaxed text-slate-600">{table.description || <span className="italic text-slate-400">No description.</span>}</p>
        {table.synonyms.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-xs font-medium tracking-wide text-slate-500 uppercase">Synonyms</span>
            {table.synonyms.map((s) => (
              <Badge key={s} tone="blue">
                {s}
              </Badge>
            ))}
          </div>
        )}
      </div>

      <section>
        <h3 className="mb-2 text-sm font-semibold text-slate-900">Columns ({table.columns.length})</h3>
        <div className="overflow-x-auto rounded-lg border border-slate-200">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-left text-xs font-semibold tracking-wide text-slate-500 uppercase">
              <tr>
                <th className={th}>Column</th>
                <th className={th}>Type</th>
                <th className={th}>Description</th>
                <th className={th}>Sample values</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {table.columns.length === 0 && (
                <tr>
                  <td colSpan={4} className="px-3 py-4 text-slate-500">
                    No columns described.
                  </td>
                </tr>
              )}
              {table.columns.map((c) => (
                <tr key={c.name} className="align-top">
                  <td className="px-3 py-2.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono font-medium text-slate-900">{c.name}</span>
                      {c.pk && <Badge tone="indigo">PK</Badge>}
                      {c.fk && (
                        <Badge tone="blue" title={c.fk === 'yes' ? 'Foreign key' : `Foreign key to ${c.fk}`}>
                          FK
                        </Badge>
                      )}
                      {c.masked && (
                        <Badge tone="amber" title="Masked for your role">
                          masked
                        </Badge>
                      )}
                      {c.pii && (
                        <Badge tone="red" title="Personally identifiable information">
                          <ShieldAlert className="h-3 w-3" />
                          PII
                        </Badge>
                      )}
                    </div>
                  </td>
                  <td className="px-3 py-2.5 font-mono text-xs whitespace-nowrap text-slate-500">{c.type}</td>
                  <td className="min-w-[14rem] px-3 py-2.5 text-slate-600">{c.description}</td>
                  <td className="px-3 py-2.5">
                    <div className="flex max-w-xs flex-wrap gap-1">
                      {c.sample_values.slice(0, 5).map((v, i) => (
                        <code key={i} className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-700">
                          {v}
                        </code>
                      ))}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <h3 className="mb-2 text-sm font-semibold text-slate-900">Relationships ({table.relationships.length})</h3>
        {table.relationships.length === 0 ? (
          <p className="text-sm text-slate-500">No relationships to other visible tables.</p>
        ) : (
          <ul className="space-y-2">
            {table.relationships.map((r, i) => (
              <li key={i} className="flex flex-col gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2.5 sm:flex-row sm:items-center">
                <div className="flex items-center gap-2 text-sm">
                  <Link2 className="h-4 w-4 text-slate-400" />
                  <span className="font-medium text-slate-900">{r.name || 'joins'}</span>
                  <ArrowRight className="h-3.5 w-3.5 text-slate-400" />
                  {known.has(r.to_table) ? (
                    <button onClick={() => onSelect(r.to_table)} className="font-mono text-indigo-600 hover:underline">
                      {r.to_table}
                    </button>
                  ) : (
                    <span className="font-mono text-slate-500" title="Not visible to your role">
                      {r.to_table}
                    </span>
                  )}
                  {r.cardinality && <Badge>{r.cardinality}</Badge>}
                </div>
                {r.join && <code className="rounded bg-slate-100 px-2 py-1 text-xs break-all text-slate-700 sm:ml-auto">{r.join}</code>}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
