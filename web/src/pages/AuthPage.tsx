import { useState, type FormEvent, type ReactNode } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import { Sparkles } from 'lucide-react'
import { useAuth } from '../auth'
import { Alert, Card, Spinner, btnPrimary, cx, inputCls } from '../components/ui'

type Errors = Partial<Record<'email' | 'password' | 'confirm' | 'fullName', string>>

export default function AuthPage({ mode }: { mode: 'login' | 'register' }) {
  const { user, login, register } = useAuth()
  const nav = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [fullName, setFullName] = useState('')
  const [errors, setErrors] = useState<Errors>({})
  const [serverError, setServerError] = useState('')
  const [busy, setBusy] = useState(false)
  const isReg = mode === 'register'

  if (user) return <Navigate to="/chat" replace />

  function validate(): Errors {
    const e: Errors = {}
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) e.email = 'Enter a valid email address.'
    if (!password) e.password = 'Password is required.'
    else if (isReg && password.length < 8) e.password = 'Use at least 8 characters.'
    if (isReg && confirm !== password) e.confirm = 'Passwords do not match.'
    if (isReg && fullName.length > 200) e.fullName = 'Name is too long.'
    return e
  }

  async function submit(ev: FormEvent) {
    ev.preventDefault()
    const e = validate()
    setErrors(e)
    setServerError('')
    if (Object.keys(e).length) return
    setBusy(true)
    try {
      if (isReg) await register(email.trim(), password, fullName.trim())
      else await login(email.trim(), password)
      nav('/chat', { replace: true })
    } catch (err) {
      setServerError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const field = (label: string, key: keyof Errors, input: ReactNode) => (
    <label className="block">
      <span className="mb-1 block text-sm font-medium text-slate-700">{label}</span>
      {input}
      {errors[key] && <span className="mt-1 block text-xs text-rose-600">{errors[key]}</span>}
    </label>
  )
  const inp = (key: keyof Errors) => cx(inputCls, errors[key] && 'border-rose-400 focus:border-rose-500 focus:ring-rose-500/20')

  return (
    <div className="flex min-h-full items-center justify-center bg-gradient-to-br from-indigo-50 via-slate-50 to-white p-4">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center justify-center gap-3">
          <div className="grid h-10 w-10 place-items-center rounded-xl bg-indigo-600 text-white shadow">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <div className="text-lg font-semibold text-slate-900">Insight Hub</div>
            <div className="text-sm text-slate-500">Governed answers from your documents and data</div>
          </div>
        </div>
        <Card className="p-6 sm:p-8">
          <h1 className="text-xl font-semibold text-slate-900">{isReg ? 'Create an account' : 'Sign in'}</h1>
          <p className="mb-6 mt-1 text-sm text-slate-500">{isReg ? 'New accounts start as viewer until an admin assigns a role.' : 'Welcome back. Enter your credentials.'}</p>
          <form onSubmit={submit} noValidate className="space-y-4">
            {isReg && field('Full name', 'fullName', <input className={inp('fullName')} value={fullName} onChange={(e) => setFullName(e.target.value)} autoComplete="name" />)}
            {field('Email', 'email', <input className={inp('email')} type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" autoFocus />)}
            {field('Password', 'password', <input className={inp('password')} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete={isReg ? 'new-password' : 'current-password'} />)}
            {isReg && field('Confirm password', 'confirm', <input className={inp('confirm')} type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" />)}
            {serverError && <Alert>{serverError}</Alert>}
            <button type="submit" disabled={busy} className={cx(btnPrimary, 'w-full py-2.5')}>
              {busy && <Spinner />}
              {isReg ? 'Create account' : 'Sign in'}
            </button>
          </form>
          <p className="mt-6 text-center text-sm text-slate-500">
            {isReg ? 'Already have an account? ' : "Don't have an account? "}
            <Link to={isReg ? '/login' : '/register'} className="font-medium text-indigo-600 hover:text-indigo-700">
              {isReg ? 'Sign in' : 'Register'}
            </Link>
          </p>
        </Card>
      </div>
    </div>
  )
}
