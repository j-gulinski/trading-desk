import { useHashRoute } from './hooks/useHashRoute.js'
import { findRoute } from './routes/routes.js'
import AppShell from './layout/AppShell.jsx'

export default function App() {
  const path = useHashRoute()
  const [section, ...rest] = path.split('/')
  const route = findRoute(section)
  const Page = route.component

  return (
    <AppShell route={route}>
      <Page subpath={rest.join('/')} />
    </AppShell>
  )
}
