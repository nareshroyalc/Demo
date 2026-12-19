import { useMemo } from 'react'
import { cx } from '../ui'
import { normJoin, shortJoin, type Catalog, type GNode, type Graph } from './data'

const W = 880
const H = 560
const CX = W / 2
const CY = H / 2

type P = { x: number; y: number }
type Placed = GNode & P & { w: number; h: number }

/** Deterministic layout: tables on an outer ellipse, concepts on an inner one aligned to their tables. */
function layout(g: Graph, catalog: Catalog): Placed[] {
  const tables = g.nodes.filter((n) => n.kind === 'table')
  const concepts = g.nodes.filter((n) => n.kind === 'concept')
  const tIndex = new Map(tables.map((t, i) => [t.name, i]))
  const anchor = (c: GNode) => {
    const idx = catalog.tables.filter((t) => t.concept?.toLowerCase() === c.name.toLowerCase()).map((t) => tIndex.get(t.name) ?? 1e9)
    return idx.length ? Math.min(...idx) : 1e9
  }
  concepts.sort((a, b) => anchor(a) - anchor(b) || a.name.localeCompare(b.name))
  const ring = (ns: GNode[], rx: number, ry: number, kind: 'table' | 'concept'): Placed[] =>
    ns.map((n, i) => {
      const a = -Math.PI / 2 + (2 * Math.PI * i) / Math.max(ns.length, 1)
      const one = ns.length === 1
      return {
        ...n,
        x: CX + (one ? 0 : rx * Math.cos(a)),
        y: CY + (one ? (kind === 'table' ? -ry : 0) : ry * Math.sin(a)),
        w: kind === 'table' ? Math.max(96, n.name.length * 7.4 + 30) : Math.max(70, n.name.length * 7 + 26),
        h: kind === 'table' ? 34 : 28,
      }
    })
  const inner = concepts.length ? 0.42 : 0
  return [...ring(tables, W / 2 - 110, H / 2 - 50, 'table'), ...ring(concepts, (W / 2 - 110) * inner, (H / 2 - 50) * inner, 'concept')]
}

const short = (s: string, n = 26) => (s.length > n ? s.slice(0, n - 1) + '…' : s)

export default function GraphView({
  graph,
  catalog,
  selected,
  highlight,
  joins,
  onSelect,
}: {
  graph: Graph
  catalog: Catalog
  selected: string | null
  highlight: Set<string>
  joins: string[]
  onSelect: (t: string) => void
}) {
  const placed = useMemo(() => layout(graph, catalog), [graph, catalog])
  const byId = useMemo(() => new Map(placed.map((p) => [p.id, p])), [placed])
  const lit = highlight.size > 0
  const path = useMemo(() => new Set(joins.map(normJoin)), [joins])

  const edges = useMemo(() => {
    const groups = new Map<string, number>()
    return graph.edges
      .filter((e) => byId.has(e.source) && byId.has(e.target) && e.source !== e.target)
      .map((e) => {
        const key = [e.source, e.target].sort().join('|')
        const k = groups.get(key) ?? 0
        groups.set(key, k + 1)
        return { ...e, k }
      })
      .map((e) => {
        const a = byId.get(e.source)!
        const b = byId.get(e.target)!
        const dx = b.x - a.x
        const dy = b.y - a.y
        const len = Math.hypot(dx, dy) || 1
        const off = e.k === 0 ? 0 : (e.k % 2 ? 1 : -1) * Math.ceil(e.k / 2) * 40
        const c = { x: (a.x + b.x) / 2 - (dy / len) * off, y: (a.y + b.y) / 2 + (dx / len) * off }
        const mid = { x: 0.25 * a.x + 0.5 * c.x + 0.25 * b.x, y: 0.25 * a.y + 0.5 * c.y + 0.25 * b.y }
        const both = a.kind === 'table' && b.kind === 'table' && highlight.has(a.name) && highlight.has(b.name)
        const onPath = e.kind === 'fk' && (path.size ? path.has(normJoin(e.label)) : both)
        return { ...e, a, b, c, mid, onPath }
      })
  }, [graph, byId, highlight, path])

  if (!placed.length) return <p className="py-10 text-center text-sm text-slate-500">No graph nodes to show.</p>

  const select = (n: Placed) => {
    if (n.kind === 'table') return onSelect(n.name)
    const t = catalog.tables.find((x) => x.concept?.toLowerCase() === n.name.toLowerCase())
    if (t) onSelect(t.name)
  }

  return (
    <div className="space-y-3">
      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-[radial-gradient(circle,_#e2e8f0_1px,_transparent_1px)] [background-size:18px_18px]">
        <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full min-w-[640px]" role="img" aria-label="Semantic layer graph">
          <defs>
            {[
              ['arrow', '#94a3b8'],
              ['arrow-lit', '#4f46e5'],
              ['arrow-onto', '#d97706'],
            ].map(([id, fill]) => (
              <marker key={id} id={id} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path d="M0,0 L10,5 L0,10 z" fill={fill} />
              </marker>
            ))}
          </defs>

          {edges.map((e, i) => {
            const dim = lit && !e.onPath
            const color = e.onPath ? '#4f46e5' : e.kind === 'ontology' ? '#d97706' : e.kind === 'fk' ? '#64748b' : '#cbd5e1'
            // stop the line at the node's edge so the arrow is visible
            const r = Math.max(e.b.w, e.b.h) / 2.4
            const dx = e.b.x - e.c.x
            const dy = e.b.y - e.c.y
            const l = Math.hypot(dx, dy) || 1
            const end = { x: e.b.x - (dx / l) * Math.min(r, l / 2), y: e.b.y - (dy / l) * Math.min(r, l / 2) }
            const label = short(e.kind === 'fk' ? shortJoin(e.label) : e.label)
            return (
              <g key={i} opacity={dim ? 0.2 : 1} className="transition-opacity">
                <title>{`${e.a.name} → ${e.b.name}: ${e.label}`}</title>
                <path
                  d={`M${e.a.x},${e.a.y} Q${e.c.x},${e.c.y} ${end.x},${end.y}`}
                  fill="none"
                  stroke={color}
                  strokeWidth={e.onPath ? 3 : e.kind === 'other' ? 1 : 1.5}
                  strokeDasharray={e.kind === 'ontology' ? '6 4' : e.kind === 'other' ? '2 4' : undefined}
                  markerEnd={e.kind === 'other' ? undefined : `url(#${e.onPath ? 'arrow-lit' : e.kind === 'ontology' ? 'arrow-onto' : 'arrow'})`}
                />
                {label && e.kind !== 'other' && (
                  <g transform={`translate(${e.mid.x},${e.mid.y})`}>
                    <rect x={-label.length * 3.1 - 6} y={-9} width={label.length * 6.2 + 12} height={18} rx={9} fill="white" stroke={color} strokeWidth={0.75} />
                    <text textAnchor="middle" dy="0.35em" fontSize="10" fill={e.onPath ? '#4338ca' : '#475569'} fontFamily="ui-monospace, monospace">
                      {label}
                    </text>
                  </g>
                )}
              </g>
            )
          })}

          {placed.map((n) => {
            const isSel = n.kind === 'table' && n.name === selected
            const dim = lit && !(n.kind === 'table' && highlight.has(n.name))
            return (
              <g
                key={n.id}
                transform={`translate(${n.x},${n.y})`}
                opacity={dim ? 0.35 : 1}
                className="cursor-pointer transition-opacity"
                onClick={() => select(n)}
                role="button"
                tabIndex={0}
                onKeyDown={(ev) => {
                  if (ev.key === 'Enter' || ev.key === ' ') select(n)
                }}
              >
                <title>{`${n.kind === 'table' ? 'Table' : 'Concept'}: ${n.name}`}</title>
                {n.kind === 'table' ? (
                  <rect
                    x={-n.w / 2}
                    y={-n.h / 2}
                    width={n.w}
                    height={n.h}
                    rx={8}
                    fill={isSel ? '#4f46e5' : 'white'}
                    stroke={isSel || (lit && highlight.has(n.name)) ? '#4f46e5' : '#94a3b8'}
                    strokeWidth={isSel || (lit && highlight.has(n.name)) ? 2.5 : 1.25}
                  />
                ) : (
                  <ellipse rx={n.w / 2} ry={n.h / 2} fill="#fffbeb" stroke="#f59e0b" strokeWidth={1.25} />
                )}
                <text
                  textAnchor="middle"
                  dy="0.35em"
                  fontSize={n.kind === 'table' ? 12.5 : 11.5}
                  fontWeight={n.kind === 'table' ? 600 : 500}
                  fontFamily={n.kind === 'table' ? 'ui-monospace, monospace' : 'Inter, system-ui, sans-serif'}
                  fill={isSel ? 'white' : n.kind === 'table' ? '#0f172a' : '#92400e'}
                >
                  {n.name}
                </text>
              </g>
            )
          })}
        </svg>
      </div>
      <Legend lit={lit} />
    </div>
  )
}

function Legend({ lit }: { lit: boolean }) {
  const item = 'flex items-center gap-1.5'
  return (
    <div className="flex flex-wrap gap-x-5 gap-y-2 text-xs text-slate-500">
      <span className={item}>
        <span className="h-3 w-5 rounded border border-slate-400 bg-white" /> Table
      </span>
      <span className={item}>
        <span className="h-3 w-5 rounded-full border border-amber-500 bg-amber-50" /> Concept
      </span>
      <span className={item}>
        <span className="w-6 border-t-2 border-slate-500" /> Join (FK)
      </span>
      <span className={item}>
        <span className="w-6 border-t-2 border-dashed border-amber-600" /> Ontology relationship
      </span>
      <span className={cx(item, !lit && 'opacity-50')}>
        <span className="w-6 border-t-[3px] border-indigo-600" /> Join path for your question
      </span>
      <span className="text-slate-400">Click a node to open its table.</span>
    </div>
  )
}
