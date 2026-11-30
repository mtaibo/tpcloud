// The home route, from the page's side: at home, the public address's heavy requests go straight to
// the local address (see web/cloud/public/sw-local.js). The server says whether this browser is at
// home and gives a token for an hour; renewed before it runs out, and right away when the worker
// finds it over. Nothing happens away from home, on the local address itself, or without workers.

let renewTimer = null

async function ask() {
  try {
    const res = await fetch('/auth/handoff/local-route', { method: 'POST' })
    return res.ok ? res.json() : null
  } catch {
    return null
  }
}

async function send(registration) {
  const info = await ask()
  const route = info?.local ? { local: info.local, token: info.token, expires_in: info.expires_in } : null
  const worker = navigator.serviceWorker.controller || registration.active || registration.waiting || registration.installing
  worker?.postMessage({ type: 'tpcloud-home-route', route })
  clearTimeout(renewTimer)
  renewTimer = setTimeout(() => send(registration), ((route?.expires_in || 600) - 120) * 1000)
}

export async function useHomeRoute() {
  if (!('serviceWorker' in navigator) || !window.isSecureContext) return
  try {
    const registration = await navigator.serviceWorker.register('/sw-local.js', { scope: '/' })
    await navigator.serviceWorker.ready
    navigator.serviceWorker.addEventListener('message', event => {
      if (event.data?.type === 'tpcloud-home-route-expired') send(registration)
    })
    // A worker that just took over has no route yet; one already running keeps it, renewed here.
    navigator.serviceWorker.addEventListener('controllerchange', () => send(registration))
    await send(registration)
  } catch {
    /* the usual way */
  }
}
