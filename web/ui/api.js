import { t } from './i18n.js'
import { confirmIdentity } from './reauth.js'

// A module at an address of its own (cli/src/modules.rs, `origin_port`) has nothing else of TPCloud's
// there but who's signed in: signing out and searching are for TPCloud's address.
export const ownAddress = /^84[4-9]\d$/.test(window.location.port)

// fetch for the auth API: JSON in and out, the server's `detail` as the error message, and
// back to /login (remembering this page) when the session is gone. A change that needs a recent
// sign-in (403 `reauth_required`) asks for a passkey or a code first, then goes again, once.
export async function api(path, options = {}) {
  try {
    return await request(path, options)
  } catch (e) {
    if (e.status !== 403 || e.message !== 'reauth_required') throw e
    if (!(await confirmIdentity())) throw new Error(t('Not changed: you didn’t confirm it’s you.', 'Sin cambios: no has confirmado que eres tú.'))
    return request(path, options)
  }
}

async function request(path, { method = 'GET', body, signedOut = 'redirect' } = {}) {
  const res = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (res.status === 401 && signedOut === 'redirect') {
    signIn()
    throw new Error(t('Your session has expired', 'Tu sesión ha caducado'))
  }
  const data = res.headers.get('content-type')?.includes('json') ? await res.json() : null
  if (!res.ok) {
    const detail = data?.detail
    const err = new Error(typeof detail === 'string' ? detail : t('Something went wrong. Try again.', 'Algo ha fallado. Vuelve a intentarlo.'))
    err.status = res.status
    throw err
  }
  return data
}

export function signIn() {
  const here = window.location.pathname + window.location.search
  window.location.href = `/auth/signin?next=${encodeURIComponent(here)}`
}

export async function signOut() {
  await fetch('/auth/passkey/logout', { method: 'POST' })
  window.location.href = '/login'
}
