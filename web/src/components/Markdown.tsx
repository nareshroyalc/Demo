import { Fragment, type ReactNode } from 'react'

// Small markdown-ish renderer: paragraphs, headings, lists, tables, code fences, **bold**, `code`, links, [doc.pdf p.N] citations.
const INLINE = /(\[[^\]]+\]\([^)\s]+\)|\*\*[^*]+\*\*|`[^`]+`|\[[^\]]*\.pdf[^\]]*\])/g

function inline(text: string, key: string): ReactNode[] {
  return text.split(INLINE).map((p, i) => {
    const k = `${key}-${i}`
    if (!p) return null
    if (p.startsWith('**') && p.endsWith('**') && p.length > 4) return <strong key={k} className="font-semibold text-slate-900">{p.slice(2, -2)}</strong>
    if (p.startsWith('`') && p.endsWith('`') && p.length > 2)
      return <code key={k} className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.85em] text-slate-800">{p.slice(1, -1)}</code>
    const link = p.match(/^\[([^\]]+)\]\(([^)\s]+)\)$/)
    if (link)
      return /^https?:\/\//.test(link[2]) ? (
        <a key={k} href={link[2]} target="_blank" rel="noreferrer" className="text-indigo-600 underline">{link[1]}</a>
      ) : (
        <span key={k}>{link[1]}</span>
      )
    if (/^\[[^\]]*\.pdf[^\]]*\]$/.test(p))
      return <span key={k} className="mx-0.5 rounded bg-indigo-50 px-1.5 py-0.5 text-xs font-medium text-indigo-700">{p.slice(1, -1)}</span>
    return <Fragment key={k}>{p}</Fragment>
  })
}

const BLOCK_START = /^\s*([-*•]\s+|\d+[.)]\s+|\||```|#{1,4}\s)/

export default function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, '\n').split('\n')
  const out: ReactNode[] = []
  let i = 0
  let k = 0
  while (i < lines.length) {
    const line = lines[i]
    if (line.trim().startsWith('```')) {
      const buf: string[] = []
      i++
      while (i < lines.length && !lines[i].trim().startsWith('```')) buf.push(lines[i++])
      i++
      out.push(<pre key={k++} className="overflow-x-auto rounded-lg bg-slate-900 p-3 text-xs leading-relaxed text-slate-100"><code>{buf.join('\n')}</code></pre>)
      continue
    }
    if (!line.trim()) {
      i++
      continue
    }
    const h = line.match(/^(#{1,4})\s+(.*)$/)
    if (h) {
      out.push(<h4 key={k++} className="pt-1 text-sm font-semibold text-slate-900">{inline(h[2], `h${k}`)}</h4>)
      i++
      continue
    }
    if (/^\s*\|/.test(line)) {
      const rows: string[] = []
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++])
      const cells = rows.filter((r) => !/^\s*\|?\s*:?-{3,}/.test(r)).map((r) => r.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim()))
      const [head, ...body] = cells
      out.push(
        <div key={k++} className="overflow-x-auto rounded-lg border border-slate-200">
          <table className="min-w-full text-xs">
            <thead className="bg-slate-50">
              <tr>{head?.map((c, j) => <th key={j} className="px-3 py-2 text-left font-semibold text-slate-700">{inline(c, `th${k}${j}`)}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {body.map((r, ri) => (
                <tr key={ri}>{r.map((c, j) => <td key={j} className="px-3 py-1.5 text-slate-700">{inline(c, `td${k}${ri}${j}`)}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>,
      )
      continue
    }
    const ul = /^\s*[-*•]\s+/
    const ol = /^\s*\d+[.)]\s+/
    if (ul.test(line) || ol.test(line)) {
      const re = ul.test(line) ? ul : ol
      const items: string[] = []
      while (i < lines.length && re.test(lines[i])) items.push(lines[i++].replace(re, ''))
      const lis = items.map((it, j) => <li key={j}>{inline(it, `li${k}${j}`)}</li>)
      out.push(re === ul ? <ul key={k++} className="list-disc space-y-1 pl-5">{lis}</ul> : <ol key={k++} className="list-decimal space-y-1 pl-5">{lis}</ol>)
      continue
    }
    const para: string[] = []
    while (i < lines.length && lines[i].trim() && (para.length === 0 || !BLOCK_START.test(lines[i]))) para.push(lines[i++])
    out.push(<p key={k++}>{para.flatMap((l, j) => (j ? [<br key={`br${j}`} />, ...inline(l, `p${k}${j}`)] : inline(l, `p${k}${j}`)))}</p>)
  }
  return <div className="space-y-3 text-sm leading-relaxed text-slate-700">{out}</div>
}
