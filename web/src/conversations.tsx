// Conversation list shared by the sidebar (Layout) and the Chat page. The selected conversation lives in the URL (/chat/:id).
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import { api, json } from './api'
import { useAuth } from './auth'

export type Conversation = { id: string; title: string; persona: string; model: string; created_at: string; updated_at: string }

type Ctx = {
  items: Conversation[]
  loaded: boolean
  refresh: () => Promise<void>
  rename: (id: string, title: string) => Promise<void>
  remove: (id: string) => Promise<void>
}

const ConversationsCtx = createContext<Ctx | null>(null)

export function ConversationsProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  const [items, setItems] = useState<Conversation[]>([])
  const [loaded, setLoaded] = useState(false)

  const refresh = useCallback(async () => {
    try {
      const list = await api<Conversation[]>('/api/conversations')
      setItems(Array.isArray(list) ? list : [])
    } catch {
      /* keep the last list; the sidebar is not critical */
    } finally {
      setLoaded(true)
    }
  }, [])

  useEffect(() => {
    setItems([])
    setLoaded(false)
    if (user) refresh()
  }, [user?.id, refresh]) // eslint-disable-line react-hooks/exhaustive-deps

  const rename = useCallback(async (id: string, title: string) => {
    const c = await api<Conversation>(`/api/conversations/${id}`, json('PATCH', { title }))
    setItems((xs) => xs.map((x) => (x.id === id ? c : x)))
  }, [])

  const remove = useCallback(async (id: string) => {
    await api<null>(`/api/conversations/${id}`, json('DELETE'))
    setItems((xs) => xs.filter((x) => x.id !== id))
  }, [])

  return <ConversationsCtx.Provider value={{ items, loaded, refresh, rename, remove }}>{children}</ConversationsCtx.Provider>
}

export function useConversations(): Ctx {
  const c = useContext(ConversationsCtx)
  if (!c) throw new Error('useConversations must be used inside ConversationsProvider')
  return c
}

export function relativeTime(iso: string): string {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  if (s < 7 * 86400) return `${Math.floor(s / 86400)}d ago`
  return new Date(iso).toLocaleDateString()
}

export function groupOf(iso: string): 'Today' | 'Yesterday' | 'Previous 7 days' | 'Earlier' {
  const d = new Date(iso)
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const day = 86400000
  if (d.getTime() >= today.getTime()) return 'Today'
  if (d.getTime() >= today.getTime() - day) return 'Yesterday'
  if (d.getTime() >= today.getTime() - 7 * day) return 'Previous 7 days'
  return 'Earlier'
}
