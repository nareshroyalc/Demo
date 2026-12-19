// Token handling + fetch helpers. Access token lives in memory only; the refresh token in localStorage.
export type User = {
  id: string
  email: string
  full_name: string
  attributes: Record<string, unknown>
  roles: string[]
  personas: string[]
  is_admin: boolean
}
export type TokenResp = { access_token: string; refresh_token: string; token_type: string; expires_in: number }
export type Persona = { id: string; name: string; description: string; tools: string[]; skills: string[] }
export type Model = { id: string; provider: string; label: string }

const RT_KEY = 'brightline.refresh_token'
let accessToken: string | null = null
let onUnauthorized: (() => void) | null = null
let refreshing: Promise<boolean> | null = null

export function setTokens(t: TokenResp) {
  accessToken = t.access_token
  localStorage.setItem(RT_KEY, t.refresh_token)
}
export function clearTokens() {
  accessToken = null
  localStorage.removeItem(RT_KEY)
}
export const getRefreshToken = () => localStorage.getItem(RT_KEY)
export function setUnauthorizedHandler(fn: (() => void) | null) {
  onUnauthorized = fn
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export function errorMessage(data: unknown, fallback: string): string {
  const d = (data as { detail?: unknown } | null)?.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d)) return d.map((x) => (x as { msg?: string })?.msg ?? String(x)).join('; ')
  const a = (data as { answer?: unknown } | null)?.answer
  if (typeof a === 'string' && a) return a
  return fallback
}

/** Single-flight: refresh tokens rotate, and reusing an old one revokes the whole family. */
export function refreshAccess(): Promise<boolean> {
  const rt = getRefreshToken()
  if (!rt) return Promise.resolve(false)
  if (!refreshing) {
    refreshing = (async () => {
      try {
        const r = await fetch('/api/auth/refresh', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh_token: rt }),
        })
        if (!r.ok) {
          clearTokens()
          return false
        }
        setTokens(await r.json())
        return true
      } catch {
        return false
      } finally {
        refreshing = null
      }
    })()
  }
  return refreshing
}

/** fetch with the bearer token; on 401 refresh once and retry, then hand over to the login redirect. */
export async function authFetch(path: string, init: RequestInit = {}, retry = true): Promise<Response> {
  const headers = new Headers(init.headers)
  if (accessToken) headers.set('Authorization', `Bearer ${accessToken}`)
  if (typeof init.body === 'string' && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  const r = await fetch(path, { ...init, headers })
  if (r.status !== 401) return r
  if (retry && (await refreshAccess())) return authFetch(path, init, false)
  clearTokens()
  onUnauthorized?.()
  return r
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await authFetch(path, init)
  const data = await r.json().catch(() => null)
  if (!r.ok) throw new ApiError(r.status, errorMessage(data, `${r.status} ${r.statusText}`))
  return data as T
}

export const json = (method: string, body?: unknown): RequestInit => ({
  method,
  body: body === undefined ? undefined : JSON.stringify(body),
})

export const uid = () =>
  typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : Math.random().toString(36).slice(2) + Date.now().toString(36)
