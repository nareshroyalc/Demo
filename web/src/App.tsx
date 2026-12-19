import { Navigate, Outlet, Route, Routes } from 'react-router-dom'
import { useAuth } from './auth'
import Layout from './components/Layout'
import { ConversationsProvider } from './conversations'
import { Spinner } from './components/ui'
import AuthPage from './pages/AuthPage'
import Chat from './pages/Chat'
import Admin from './pages/Admin'
import Semantic from './pages/Semantic'
import MyAccess from './pages/MyAccess'

function Protected() {
  const { user, ready } = useAuth()
  if (!ready)
    return (
      <div className="grid h-full place-items-center text-slate-500">
        <Spinner />
      </div>
    )
  if (!user) return <Navigate to="/login" replace />
  return (
    <ConversationsProvider>
      <Layout>
        <Outlet />
      </Layout>
    </ConversationsProvider>
  )
}

function AdminOnly() {
  const { user } = useAuth()
  return user?.is_admin ? <Admin /> : <Navigate to="/chat" replace />
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<AuthPage mode="login" />} />
      <Route path="/register" element={<AuthPage mode="register" />} />
      <Route element={<Protected />}>
        <Route path="/chat" element={<Chat />} />
        <Route path="/chat/:id" element={<Chat />} />
        <Route path="/semantic" element={<Semantic />} />
        <Route path="/access" element={<MyAccess />} />
        <Route path="/admin" element={<AdminOnly />} />
      </Route>
      <Route path="*" element={<Navigate to="/chat" replace />} />
    </Routes>
  )
}
