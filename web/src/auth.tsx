import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { api, clearTokens, errorMessage, getRefreshToken, refreshAccess, setTokens, setUnauthorizedHandler, type User } from './api'

type AuthCtx = {
  user: User | null
  ready: boolean
  login(email: string, password: string): Promise<void>
  register(email: string, password: string, fullName: string): Promise<void>
  logout(): Promise<void>
}
const Ctx = createContext<AuthCtx | null>(null)

async function post(path: string, body: unknown) {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const data = await r.json().catch(() => null)
  if (!r.ok) throw new Error(errorMessage(data, `Request failed (${r.status})`))
  return data
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [ready, setReady] = useState(false)

  useEffect(() => {
    let alive = true
    setUnauthorizedHandler(() => setUser(null))
    ;(async () => {
      if (getRefreshToken() && (await refreshAccess())) {
        try {
          const me = await api<User>('/api/auth/me')
          if (alive) setUser(me)
        } catch {
          /* 401 handled by the unauthorized handler */
        }
      }
      if (alive) setReady(true)
    })()
    return () => {
      alive = false
    }
  }, [])

  async function login(email: string, password: string) {
    setTokens(await post('/api/auth/login', { email, password }))
    setUser(await api<User>('/api/auth/me'))
  }
  async function register(email: string, password: string, fullName: string) {
    await post('/api/auth/register', { email, password, full_name: fullName })
    await login(email, password)
  }
  async function logout() {
    const rt = getRefreshToken()
    if (rt) await post('/api/auth/logout', { refresh_token: rt }).catch(() => null)
    clearTokens()
    setUser(null)
  }

  return <Ctx.Provider value={{ user, ready, login, register, logout }}>{children}</Ctx.Provider>
}

export function useAuth() {
  const c = useContext(Ctx)
  if (!c) throw new Error('useAuth outside AuthProvider')
  return c
}
