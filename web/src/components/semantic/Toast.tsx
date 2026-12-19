import { useEffect } from 'react'
import { CheckCircle2, X, XCircle } from 'lucide-react'
import { cx } from '../ui'

export type ToastMsg = { msg: string; err?: boolean; id: number } | null

export default function Toast({ toast, onClose }: { toast: ToastMsg; onClose: () => void }) {
  useEffect(() => {
    if (!toast) return
    const t = setTimeout(onClose, 4000)
    return () => {
      clearTimeout(t)
    }
  }, [toast, onClose])
  if (!toast) return null
  const Icon = toast.err ? XCircle : CheckCircle2
  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-4 z-50 flex justify-center px-4 sm:justify-end">
      <div
        role="status"
        className={cx(
          'pointer-events-auto flex max-w-sm items-start gap-2 rounded-xl border bg-white px-4 py-3 text-sm shadow-lg',
          toast.err ? 'border-rose-200 text-rose-700' : 'border-emerald-200 text-emerald-700',
        )}
      >
        <Icon className="mt-0.5 h-4 w-4 shrink-0" />
        <span className="whitespace-pre-line">{toast.msg}</span>
        <button onClick={onClose} className="ml-2 text-slate-400 hover:text-slate-700" title="Dismiss">
          <X className="h-4 w-4" />
        </button>
      </div>
    </div>
  )
}
