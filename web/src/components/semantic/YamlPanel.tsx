import { useEffect, useState } from 'react'
import { Check, Copy, Pencil, Save, X } from 'lucide-react'
import { ApiError } from '../../api'
import { Alert, Spinner, btnGhost, btnPrimary, cx } from '../ui'
import { getYaml, putYaml } from './data'

export default function YamlPanel({ table, isAdmin, onSaved }: { table: string; isAdmin: boolean; onSaved: (msg: string) => void }) {
  const [text, setText] = useState<string | null>(null)
  const [loadErr, setLoadErr] = useState<string | null>(null)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveErr, setSaveErr] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    let alive = true
    setText(null)
    setLoadErr(null)
    setEditing(false)
    setSaveErr(null)
    getYaml(table)
      .then((t) => {
        if (alive) setText(t)
      })
      .catch((e: unknown) => {
        if (!alive) return
        const s = e instanceof ApiError ? e.status : 0
        setLoadErr(s === 403 ? 'Your role cannot view the YAML for this table.' : (e as Error).message)
      })
    return () => {
      alive = false
    }
  }, [table, reload])

  async function copy() {
    try {
      await navigator.clipboard.writeText(text ?? '')
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      /* clipboard blocked (insecure context) */
    }
  }

  async function save() {
    setSaving(true)
    setSaveErr(null)
    try {
      await putYaml(table, draft)
      setEditing(false)
      onSaved(`Saved ${table}.yaml`)
      setReload((n) => n + 1)
    } catch (e) {
      const s = e instanceof ApiError ? e.status : 0
      setSaveErr(s === 403 ? 'Only admins can edit the semantic layer.' : (e as Error).message)
    } finally {
      setSaving(false)
    }
  }

  if (loadErr) return <Alert>{loadErr}</Alert>
  if (text === null)
    return (
      <div className="flex items-center gap-2 py-10 text-sm text-slate-500">
        <Spinner /> Loading YAML...
      </div>
    )

  const lines = (editing ? draft : text).split('\n')
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm text-slate-500">{table}.yaml</span>
        <span className="text-xs text-slate-400">{lines.length} lines</span>
        <div className="ml-auto flex gap-2">
          {editing ? (
            <>
              <button className={btnGhost} onClick={() => setEditing(false)} disabled={saving}>
                <X className="h-4 w-4" /> Cancel
              </button>
              <button className={btnPrimary} onClick={save} disabled={saving || draft === text}>
                {saving ? <Spinner /> : <Save className="h-4 w-4" />} Save
              </button>
            </>
          ) : (
            <>
              <button className={btnGhost} onClick={copy}>
                {copied ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}
                {copied ? 'Copied' : 'Copy'}
              </button>
              {isAdmin && (
                <button
                  className={btnPrimary}
                  onClick={() => {
                    setDraft(text)
                    setSaveErr(null)
                    setEditing(true)
                  }}
                >
                  <Pencil className="h-4 w-4" /> Edit
                </button>
              )}
            </>
          )}
        </div>
      </div>
      {saveErr && (
        <Alert>
          <div className="font-medium">Validation failed</div>
          <pre className="mt-1 font-mono text-xs whitespace-pre-wrap">{saveErr}</pre>
        </Alert>
      )}
      {editing ? (
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          spellCheck={false}
          className={cx(
            'h-[28rem] w-full resize-y rounded-lg border bg-slate-950 p-4 font-mono text-xs leading-5 text-slate-100 outline-none focus:ring-2',
            saveErr ? 'border-rose-400 focus:ring-rose-500/30' : 'border-slate-700 focus:ring-indigo-500/30',
          )}
        />
      ) : (
        <div className="max-h-[32rem] overflow-auto rounded-lg border border-slate-800 bg-slate-950 py-3 font-mono text-xs leading-5">
          <table className="border-collapse">
            <tbody>
              {lines.map((l, i) => (
                <tr key={i}>
                  <td className="pr-4 pl-4 text-right align-top text-slate-600 select-none">{i + 1}</td>
                  <td className="pr-4 whitespace-pre text-slate-100">
                    <YamlLine line={l} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

/** Tiny highlighter: comments, keys, list dashes. */
function YamlLine({ line }: { line: string }) {
  if (/^\s*#/.test(line)) return <span className="text-slate-500">{line}</span>
  const m = line.match(/^(\s*-?\s*)([\w.\-"' ]+?)(:)(\s.*|$)/)
  if (!m) return <span>{line || ' '}</span>
  return (
    <>
      <span className="text-slate-500">{m[1]}</span>
      <span className="text-sky-300">{m[2]}</span>
      <span className="text-slate-500">{m[3]}</span>
      <span className="text-amber-200">{m[4]}</span>
    </>
  )
}
