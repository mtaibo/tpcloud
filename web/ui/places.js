import { t } from './i18n.js'

// Everywhere this person can go: the apps this server runs (auth lists them in /auth/passkey/me),
// then what goes in the menu. Only what's used every day is `main`, in the bar.
export function places(user) {
  const has = m => user?.modules?.includes(m)
  const external = user?.external_modules || []
  return [
    { id: 'home', name: t('Home', 'Inicio'), icon: 'squares', href: '/', main: true },
    has('store') && { id: 'store', name: t('Files', 'Archivos'), icon: 'folder', href: '/store/', main: true },
    has('store') && { id: 'photos', name: t('Photos', 'Fotos'), icon: 'photo', href: '/photos/', main: true },
    has('home') && { id: 'house', name: t('House', 'Casa'), icon: 'house', href: '/home/', main: true },
    has('brain') && { id: 'brain', name: t('Brain', 'Cerebro'), icon: 'brain', href: '/brain/', main: true },
    ...external.map(m => ({ id: m.path, name: m.title, icon: m.icon, href: `${m.path.replace(/\/$/, '')}/`, external: true })),
    has('machines') && user?.is_admin && { id: 'machines', name: t('Computers', 'Equipos'), icon: 'desktop', href: '/machines/' },
  ].filter(Boolean)
}
