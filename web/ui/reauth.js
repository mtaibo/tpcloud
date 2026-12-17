import { ask } from './dialog.js'
import { t } from './i18n.js'
import { getCredential, passkeysSupported } from './webauthn.js'

// Sensitive changes (passkeys, password, two-step verification, approving a sign-in, users and the
// server) need the owner to have proved who they are in the last few minutes: the server answers
// 403 `reauth_required`, and api() calls this, then tries again. Resolves true once confirmed,
// false if the person cancels.

async function post(path, body) {
  const res = await fetch(path, {
    method: 'POST',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = res.headers.get('content-type')?.includes('json') ? await res.json() : null
  if (!res.ok) {
    const err = new Error(typeof data?.detail === 'string' ? data.detail : t('Something went wrong. Try again.', 'Algo ha fallado. Vuelve a intentarlo.'))
    err.status = res.status
    throw err
  }
  return data
}

async function withPasskey() {
  const options = await post('/auth/reauth/passkey/begin')
  const credential = await getCredential(options)
  await post('/auth/reauth/passkey/complete', credential)
}

async function withSecret(kind) {
  const code = kind === 'totp'
  const value = await ask({
    title: code ? t('Enter a code', 'Introduce un código') : t('Enter your password', 'Introduce tu contraseña'),
    message: code
      ? t('The 6-digit code from your authenticator app.', 'El código de 6 cifras de tu app de autenticación.')
      : t('To set up a passkey or two-step verification.', 'Para configurar una passkey o la verificación en dos pasos.'),
    field: code
      ? { value: '', placeholder: '123456', type: 'text', inputmode: 'numeric', autocomplete: 'one-time-code' }
      : { value: '', placeholder: t('Password', 'Contraseña'), type: 'password', autocomplete: 'current-password' },
    actions: [
      { label: t('Cancel', 'Cancelar'), role: 'cancel', value: null },
      { label: t('Confirm', 'Confirmar'), role: 'default', value: '__field__' },
    ],
  })
  if (value === null || value === undefined) return false
  await post(code ? '/auth/reauth/totp' : '/auth/reauth/password', code ? { code: value } : { password: value })
  return true
}

let pending = null

export function confirmIdentity() {
  // Several requests failing at once (a page loading) share one confirmation.
  pending ??= run().finally(() => { pending = null })
  return pending
}

async function run() {
  const res = await fetch('/auth/reauth/methods')
  if (res.status === 401) {
    const here = window.location.pathname + window.location.search
    window.location.href = `/auth/signin?next=${encodeURIComponent(here)}`
    return false
  }
  if (!res.ok) return false
  const methods = await res.json()
  const passkey = methods.passkey && passkeysSupported()
  const actions = [{ label: t('Cancel', 'Cancelar'), role: 'cancel', value: null }]
  if (methods.totp) actions.push({ label: t('Use a code', 'Usar un código'), role: 'default', value: 'totp' })
  if (passkey) actions.push({ label: t('Use passkey', 'Usar passkey'), role: 'default', value: 'passkey' })
  if (methods.password) actions.push({ label: t('Use password', 'Usar contraseña'), role: 'default', value: 'password' })
  if (actions.length === 1) return false

  for (;;) {
    const how = actions.length === 2
      ? actions[1].value
      : await ask({
        title: t('Confirm it’s you', 'Confirma que eres tú'),
        message: t('This change needs you to sign in again.', 'Este cambio necesita que vuelvas a iniciar sesión.'),
        actions,
      })
    if (!how) return false
    try {
      if (how === 'passkey') {
        await withPasskey()
        return true
      }
      if (await withSecret(how)) return true
      return false
    } catch (e) {
      // Cancelled at the browser's passkey sheet: ask again how (or let them cancel).
      if (e?.name === 'NotAllowedError' || e?.name === 'AbortError') {
        if (actions.length === 2) return false
        continue
      }
      await ask({ title: t('Couldn’t confirm it', 'No se ha podido confirmar'), message: e.message, actions: [{ label: t('OK', 'Aceptar'), role: 'default', value: true }] })
      if (actions.length === 2 && how !== 'passkey') continue
      if (actions.length === 2) return false
    }
  }
}
