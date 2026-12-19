// Semantic layer API client + normalizers. The backend shapes are normalized defensively so the
// UI keeps working if field names differ slightly (dict vs list, from/source, join vs on, ...).
import { ApiError, authFetch, errorMessage } from '../../api'

export type SemColumn = { name: string; type: string; description: string; sample_values: string[]; pii: boolean; masked: boolean; pk: boolean; fk: string | null }
export type SemRel = { name: string; to_table: string; join: string; cardinality: string }
export type SemTable = {
  name: string
  description: string
  concept: string | null
  synonyms: string[]
  row_count: number | null
  primary_key: string[]
  columns: SemColumn[]
  relationships: SemRel[]
}
export type Concept = { name: string; description: string; tables: string[] }
export type OntoRel = { name: string; from: string; to: string; description: string }
export type Catalog = { tables: SemTable[]; concepts: Concept[]; ontology: OntoRel[]; total_tables: number | null }
export type Relevant = { table: string; score: number; reason: string; join_keys: string[] }
export type Found = { question: string; items: Relevant[]; joins: string[]; phrases: string[]; note: string; graph: string; retrieval: string }
export type GNode = { id: string; name: string; kind: 'table' | 'concept' }
export type GEdge = { source: string; target: string; label: string; kind: 'fk' | 'ontology' | 'other' }
export type Graph = { nodes: GNode[]; edges: GEdge[]; source: string }

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Obj = Record<string, any>
export const str = (v: unknown): string => (v == null ? '' : typeof v === 'string' ? v : typeof v === 'object' ? JSON.stringify(v) : String(v))
const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : v == null || v === '' ? [] : [v])
const obj = (x: unknown): Obj => (x && typeof x === 'object' ? (x as Obj) : { name: x })
/** A list, or a dict keyed by name -> list of {name, ...value}. */
const items = (v: unknown): Obj[] =>
  Array.isArray(v)
    ? v.map(obj)
    : v && typeof v === 'object'
      ? Object.entries(v as Obj).map(([k, x]) => (x && typeof x === 'object' && !Array.isArray(x) ? { name: k, ...x } : { name: k, value: x }))
      : []
const num = (v: unknown): number | null => (v == null || v === '' || isNaN(Number(v)) ? null : Number(v))

export function joinStr(r: unknown): string {
  if (r == null) return ''
  if (typeof r === 'string') return r
  if (Array.isArray(r)) return r.map(joinStr).filter(Boolean).join(' AND ')
  const o = r as Obj
  const j = o.join ?? o.on ?? o.join_on ?? o.condition ?? o.expression
  if (j != null) return joinStr(j)
  const l = o.left ?? o.from_key ?? (o.from_column ? `${o.from_table ?? o.from ?? ''}.${o.from_column}` : null)
  const rt = o.right ?? o.to_key ?? (o.to_column ? `${o.to_table ?? o.to ?? ''}.${o.to_column}` : null)
  if (l && rt) return `${str(l)} = ${str(rt)}`
  return str(r)
}

function normTable(t: Obj): SemTable {
  const name = str(t.name ?? t.table)
  const primary_key = list(t.primary_key ?? t.pk).map(str)
  const pkSet = new Set(primary_key)
  const relationships: SemRel[] = items(t.relationships ?? t.joins).map((r) => ({
    name: str(r.name ?? r.label ?? r.type),
    to_table: str(r.to_table ?? r.to ?? r.target ?? r.table),
    join: joinStr(r),
    cardinality: str(r.cardinality),
  }))
  // FK columns: explicit flags, or `<this_table>.<col>` on either side of a join expression.
  const fkFromJoin = new Map<string, string>()
  for (const r of relationships)
    for (const m of r.join.matchAll(/(\w+)\.(\w+)/g)) if (m[1] === name && !fkFromJoin.has(m[2])) fkFromJoin.set(m[2], r.to_table)
  const columns: SemColumn[] = items(t.columns).map((c) => {
    const cn = str(c.name ?? c.column)
    const fk = c.foreign_key ?? c.references ?? c.fk
    return {
      name: cn,
      type: str(c.type ?? c.data_type ?? c.value),
      description: str(c.description),
      sample_values: list(c.sample_values ?? c.samples ?? c.examples).map(str),
      pii: !!(c.pii ?? c.is_pii),
      masked: !!c.masked,
      pk: !!(c.primary_key === true || c.pk === true) || pkSet.has(cn),
      fk: fk && fk !== true ? str(fk) : fk === true || fkFromJoin.has(cn) ? (fkFromJoin.get(cn) ?? 'yes') : null,
    }
  })
  return {
    name,
    description: str(t.description),
    concept: t.concept ? str(typeof t.concept === 'object' ? (t.concept.name ?? t.concept.id) : t.concept) : null,
    synonyms: list(t.synonyms).map(str),
    row_count: num(t.row_count ?? t.rows),
    primary_key,
    columns,
    relationships,
  }
}

export function normCatalog(d: unknown): Catalog {
  const o = obj(d)
  const tables = items(Array.isArray(d) ? d : (o.tables ?? [])).map(normTable)
  const onto = obj(o.ontology ?? {})
  const concepts: Concept[] = items(onto.concepts ?? o.concepts).map((c) => ({
    name: str(c.name ?? c.id ?? c.label),
    description: str(c.description ?? (typeof c.value === 'string' ? c.value : '')),
    tables: list(c.tables ?? c.mapped_tables ?? c.table).map(str),
  }))
  for (const t of tables) {
    if (!t.concept) continue
    let c = concepts.find((x) => x.name.toLowerCase() === t.concept!.toLowerCase())
    if (!c) concepts.push((c = { name: t.concept, description: '', tables: [] }))
    if (!c.tables.includes(t.name)) c.tables.push(t.name)
  }
  const ontology: OntoRel[] = items(onto.relationships ?? onto.relations ?? onto.edges ?? o.ontology_relationships).map((r) => ({
    name: str(r.name ?? r.type ?? r.label ?? r.predicate),
    from: str(r.from ?? r.source ?? r.subject ?? r.from_concept),
    to: str(r.to ?? r.target ?? r.object ?? r.to_concept),
    description: str(r.description),
  }))
  const hidden = num(o.hidden_tables ?? o.hidden)
  const total = num(o.total_tables ?? o.total) ?? (hidden != null ? tables.length + hidden : null)
  return { tables, concepts, ontology, total_tables: total }
}

export function normFound(question: string, d: unknown): Found {
  const o = obj(d)
  if (o.error && !o.tables) throw new ApiError(403, str(o.error)) // guard.call denies with 200 + {error}
  const raw = Array.isArray(d) ? d : (o.tables ?? o.results ?? [])
  const joins = list(o.joins ?? o.join_path ?? o.join_keys).map(joinStr).filter(Boolean)
  const found: Relevant[] = items(raw).map((x) => {
    const table = str(x.table ?? x.name)
    const own = list(x.join_keys ?? x.joins).map(joinStr).filter(Boolean)
    // backend returns joins for the whole path; attach each to the tables it touches
    const re = new RegExp(`\\b${table.replace(/[^\w]/g, '')}\\.`)
    return { table, score: num(x.score) ?? 0, reason: str(x.reason ?? x.why), join_keys: own.length ? own : joins.filter((j) => re.test(j)) }
  })
  return {
    question,
    items: found,
    joins,
    phrases: list(o.relationships).map(str),
    note: str(o.note),
    graph: str(o.graph),
    retrieval: str(o.retrieval),
  }
}

/** "orders.customer_id = customers.id" -> "customer_id → id" (short graph label). */
export function shortJoin(j: string): string {
  const m = j.match(/^\s*\w+\.(\w+)\s*=\s*\w+\.(\w+)\s*$/)
  return m ? (m[1] === m[2] ? m[1] : `${m[1]} → ${m[2]}`) : j
}
export const normJoin = (j: string) => j.replace(/\s+/g, '').toLowerCase()

const stripPrefix = (s: string) => s.replace(/^(table|concept)[:/]/i, '')

export function normGraph(d: unknown): Graph {
  const o = obj(d)
  const nodes: GNode[] = items(o.nodes).map((n) => {
    const kindHint = str(n.type ?? n.kind ?? n.group ?? n.labels ?? n.label)
    const id = str(n.id ?? n.name)
    return { id, name: stripPrefix(str(n.name ?? n.table ?? n.title ?? id)), kind: /concept/i.test(kindHint) || /^concept[:/]/i.test(id) ? 'concept' : 'table' }
  })
  const kind = new Map(nodes.map((n) => [n.id, n.kind]))
  const edges: GEdge[] = items(o.edges ?? o.links).map((e) => {
    const source = str(e.source ?? e.from ?? e.start)
    const target = str(e.target ?? e.to ?? e.end)
    const t = str(e.kind ?? e.type ?? e.category)
    const both = kind.get(source) === 'table' && kind.get(target) === 'table'
    return {
      source,
      target,
      label: str(e.label ?? e.name ?? e.relationship ?? (e.join ? joinStr(e.join) : '') ?? e.type) || joinStr(e.on ?? e.join_key ?? '') || t,
      kind: /fk|join|foreign/i.test(t) || both ? 'fk' : /onto|concept/i.test(t) || kind.get(source) === 'concept' ? 'ontology' : 'other',
    }
  })
  return { nodes, edges, source: str(o.source) || 'memory' }
}

/** Fallback when /api/semantic/graph is unavailable: derive the same picture from the catalog. */
export function graphFromCatalog(c: Catalog): Graph {
  const nodes: GNode[] = [
    ...c.tables.map((t) => ({ id: `t:${t.name}`, name: t.name, kind: 'table' as const })),
    ...c.concepts.map((x) => ({ id: `c:${x.name}`, name: x.name, kind: 'concept' as const })),
  ]
  const seen = new Set<string>()
  const edges: GEdge[] = []
  for (const t of c.tables) {
    for (const r of t.relationships) {
      const key = [t.name, r.to_table].sort().join('|')
      if (seen.has(key) || !c.tables.some((x) => x.name === r.to_table)) continue
      seen.add(key)
      edges.push({ source: `t:${t.name}`, target: `t:${r.to_table}`, label: r.name || r.join, kind: 'fk' })
    }
    if (t.concept) edges.push({ source: `t:${t.name}`, target: `c:${t.concept}`, label: 'is a', kind: 'other' })
  }
  for (const r of c.ontology) edges.push({ source: `c:${r.from}`, target: `c:${r.to}`, label: r.name, kind: 'ontology' })
  return { nodes, edges, source: 'catalog' }
}

/** Turn a FastAPI error body into readable text (handles {detail: {errors: [...]}} too). */
export function describeError(data: unknown, fallback: string): string {
  const d = (data as Obj | null)?.detail
  if (d && typeof d === 'object' && !Array.isArray(d)) {
    const head = str(d.message ?? d.error ?? '')
    const errs = list(d.errors).map((e) => (typeof e === 'string' ? e : str(obj(e).msg ?? obj(e).message ?? e)))
    return [head, ...errs].filter(Boolean).join('\n') || fallback
  }
  return errorMessage(data, fallback)
}

async function fail(r: Response): Promise<never> {
  const data = await r.json().catch(() => null)
  throw new ApiError(r.status, describeError(data, `${r.status} ${r.statusText}`))
}

export async function getJson(path: string): Promise<unknown> {
  const r = await authFetch(path)
  if (!r.ok) await fail(r)
  return r.json()
}

const yamlPath = (t: string) => `/api/semantic/tables/${encodeURIComponent(t)}/yaml`

export async function getYaml(table: string): Promise<string> {
  const r = await authFetch(yamlPath(table))
  if (!r.ok) await fail(r)
  if ((r.headers.get('content-type') ?? '').includes('json')) {
    const d = obj(await r.json())
    return str(d.yaml ?? d.content ?? d.text ?? d)
  }
  return r.text()
}

export async function putYaml(table: string, yaml: string): Promise<unknown> {
  const r = await authFetch(yamlPath(table), { method: 'PUT', body: JSON.stringify({ yaml }) })
  if (!r.ok) await fail(r)
  return r.json().catch(() => null)
}

export async function rebuild(): Promise<unknown> {
  const r = await authFetch('/api/semantic/rebuild', { method: 'POST' })
  if (!r.ok) await fail(r)
  return r.json().catch(() => null)
}
