import { Component, type ErrorInfo, type ReactNode } from 'react'

type State = { error: Error | null }

/** Top-level safety net: a render error shows a message with a Reload button instead of a blank page. */
export default class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('UI error', error, info.componentStack)
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children
    return (
      <div className="grid h-full place-items-center p-6">
        <div className="w-full max-w-lg rounded-xl border border-rose-200 bg-white p-6 shadow-sm">
          <h1 className="text-base font-semibold text-slate-900">Something went wrong</h1>
          <p className="mt-1 text-sm text-slate-600">The page hit an error. Reloading usually fixes it; your login is kept.</p>
          <pre className="mt-3 max-h-48 overflow-auto rounded-lg bg-rose-50 p-3 text-xs text-rose-700">{String(error?.message || error)}</pre>
          <div className="mt-4 flex gap-2">
            <button
              onClick={() => window.location.assign('/chat')}
              className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700"
            >
              Reload
            </button>
            <button onClick={() => this.setState({ error: null })} className="rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50">
              Try again
            </button>
          </div>
        </div>
      </div>
    )
  }
}
