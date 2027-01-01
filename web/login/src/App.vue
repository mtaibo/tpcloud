<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import Logo from '@ui/Logo.vue'
import ListSection from '@ui/ListSection.vue'
import ListRow from '@ui/ListRow.vue'
import Spinner from '@ui/Spinner.vue'
import Toggle from '@ui/Toggle.vue'
import { conditionalSupported, getCredential, passkeysSupported } from '@ui/webauthn.js'
import PasswordInput from '@ui/PasswordInput.vue'
import QRCode from 'qrcode'
import QrPanel from './QrPanel.vue'

const step = ref('start') // start | email | password | totp | enroll | qr | done | leaving
// Setting up two-step verification during a password sign-in: the code to scan and its secret.
const enrollSvg = ref('')
const enrollSecret = ref('')
const email = ref('')
const password = ref('')
const code = ref('')
const remember = ref(true)
const busy = ref('') // which action is running
const error = ref('')
// On a network with a domain, its passkeys are the domain's: at cloud.local they're used at the main
// address (a quick visit there and back). The address, when this one is such a place.
const passkeyHome = ref('')
const passkeyHost = computed(() => (passkeyHome.value ? new URL(passkeyHome.value).hostname : ''))
let homeOnline = false
const shaking = ref(false)
const ready = ref(false)
const wide = ref(window.matchMedia('(min-width: 900px)').matches)

const emailInput = ref(null)
const passwordInput = ref(null)
const codeInput = ref(null)

const hasPasskeys = passkeysSupported()
const split = computed(() => wide.value && step.value === 'start')
// Steps that share a screen keep one pane, so nothing animates between them: email and password
// are one form (the password row opens under the email, as in Apple's sign-in), "done" and
// "leaving" are one screen.
const pane = computed(() => ({ leaving: 'done', email: 'credentials', password: 'credentials' }[step.value] || step.value))
const canGoBack = computed(() => !['start', 'done', 'leaving'].includes(step.value))
let conditional = null

const titles = {
  start: 'Log in',
  email: 'Sign in',
  password: 'Sign in',
  totp: 'Two-step verification',
  enroll: 'Set up two-step verification',
  qr: 'Use another device',
  done: "You're in",
  leaving: "You're in",
}
const subtitles = computed(() => ({
  start: 'Your files, your photos and your home, in TPCloud.',
  email: "Enter your account's email. If you saved a passkey, your browser will offer it right here.",
  password: "Enter your account's email. If you saved a passkey, your browser will offer it right here.",
  totp: 'Enter the 6-digit code from your authenticator app.',
  enroll: 'A password alone isn\'t enough to sign in. Scan this with an authenticator app (like Passwords on iPhone), then enter the code it shows.',
  qr: 'Scan the code with an iPhone that is already signed in.',
  done: 'One last thing before you go in.',
  leaving: 'One moment…',
}[step.value]))

function fail(e) {
  if (e?.name === 'NotAllowedError' || e?.name === 'AbortError') {
    error.value = ''
    return
  }
  // The browser won't use this network's passkeys at this address (they belong to its main
  // domain, and this browser doesn't take the domain's list of related addresses).
  if (e?.name === 'SecurityError') {
    e = new Error('Passkeys don\'t work at this address in this browser. Use your email and password, or sign in at your main address: this one picks the session up.')
  }
  error.value = e?.message || 'Something went wrong. Please try again.'
  shaking.value = false
  requestAnimationFrame(() => { shaking.value = true })
}

async function post(path, body) {
  const res = await fetch(path, {
    method: 'POST',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = res.headers.get('content-type')?.includes('json') ? await res.json() : null
  if (!res.ok) {
    let message = data?.detail || 'Something went wrong. Please try again.'
    // Three wrong passwords or codes: say until when, in this device's own time.
    if (data?.locked_until) {
      const until = new Date(data.locked_until).toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' })
      message = message.replace('locked for a day', `locked until ${until}`)
    }
    throw new Error(message)
  }
  return data
}

// Signed in: ask whether to keep this browser signed in, then go on.
function finish() {
  stopConditional()
  error.value = ''
  step.value = 'done'
}

// Let in from a phone: the phone already decided how long this stays signed in, so go straight on
// while the QR panel shows "Approved".
// Sent here by another of the network's addresses to sign in with a passkey (cloud.local, where the
// browser won't use the passkeys of the main domain): back there once signed in, and that address
// picks the session up. Only ever an address of this network.
let returnTo = null
async function returnAddress() {
  if (!returnTo) return null
  try {
    const card = await (await fetch('/auth/network', { cache: 'no-store' })).json()
    const target = new URL(returnTo)
    if (card.addresses.some(a => new URL(a.url).origin === target.origin)) return target.href
  } catch { /* not a valid address */ }
  return null
}

async function finishFromQr() {
  stopConditional()
  error.value = ''
  let next = '/'
  try { next = (await post('/auth/login/continue')).next || '/' } catch { /* home it is */ }
  window.location.replace((await returnAddress()) || (await alsoThere(next)))
}

async function leave(rememberChoice) {
  if (busy.value) return
  busy.value = 'continue'
  try {
    if (rememberChoice !== null) await post('/auth/login/remember', { remember: rememberChoice })
  } catch { /* stays a browser-session sign-in */ }
  let next = '/'
  try { next = (await post('/auth/login/continue')).next || '/' } catch { /* home it is */ }
  step.value = 'leaving'
  const target = (await returnAddress()) || (await alsoThere(next))
  setTimeout(() => window.location.replace(target), 350)
}

// Signed in at a local address (cloud.local): the same session goes to the public one too, with a
// quick trip there and back, so that browser is signed in at both and Devices shows it once.
// (The public page can't ask a local address itself without the browser asking for permission.)
async function alsoThere(next) {
  try {
    const info = await begin()
    const pub = info?.online && info.addresses.find(a => a.kind === 'public')
    if (pub) return `${pub.origin}/auth/handoff/pull?back=${encodeURIComponent(window.location.origin + next)}`
  } catch { /* stays signed in here only */ }
  return next
}

function go(to) {
  error.value = ''
  step.value = to
}

// ---- Passkeys ----

function stopConditional() {
  conditional?.abort()
  conditional = null
}

async function startConditional() {
  // Passkeys used at the main address: nothing to offer in this field here.
  if (passkeyHome.value || !(await conditionalSupported())) return
  stopConditional()
  const controller = new AbortController()
  conditional = controller
  try {
    const options = await post('/auth/passkey/login/begin')
    const credential = await getCredential(options, { mediation: 'conditional', signal: controller.signal })
    busy.value = 'passkey'
    await post(`/auth/passkey/login/complete?remember=false`, credential)
    await finish()
  } catch (e) {
    // Autofill is only a shortcut: a browser that won't offer passkeys here says nothing.
    if (conditional === controller && e?.name !== 'SecurityError') fail(e)
  } finally {
    if (conditional === controller) conditional = null
    busy.value = ''
  }
}

async function signInWithPasskey(forEmail = '') {
  if (busy.value) return
  stopConditional()
  busy.value = 'passkey'
  error.value = ''
  if (passkeyHome.value) {
    busy.value = ''
    if (homeOnline && (await passkeyAtMainAddress())) return
    return fail(new Error(`Passkeys for this network work at ${new URL(passkeyHome.value).hostname}, which can't be reached right now. Use your email and password.`))
  }
  try {
    const query = forEmail ? `?email=${encodeURIComponent(forEmail)}` : ''
    const options = await post(`/auth/passkey/login/begin${query}`)
    const credential = await getCredential(options)
    await post(`/auth/passkey/login/complete?remember=false`, credential)
    await finish()
  } catch (e) {
    // This browser won't use the main domain's passkeys at this address (Safari at cloud.local):
    // sign in with it at the main address, which sends this browser back here signed in.
    if (e?.name === 'SecurityError' && (await passkeyAtMainAddress())) return
    fail(e)
  } finally {
    busy.value = ''
  }
}

async function passkeyAtMainAddress() {
  try {
    const info = await begin()
    const here = window.location.origin.toLowerCase()
    const target = info?.online && (info.passkey_address || info.addresses.find(a => a.kind === 'public' && a.origin !== here)?.origin)
    if (!target) return false
    step.value = 'leaving'
    window.location.replace(`${target}/login?then=${encodeURIComponent(`${here}/login`)}`)
    return true
  } catch {
    return false
  }
}

// ---- Email, password, code ----

function continueWithEmail() {
  if (!email.value.includes('@')) return fail(new Error('Enter a valid email.'))
  stopConditional()
  go('password')
}

async function signInWithPassword() {
  if (busy.value || !password.value) return
  busy.value = 'password'
  error.value = ''
  try {
    const data = await post('/auth/password/login', { email: email.value, password: password.value, remember: false })
    if (data.enroll) await startEnrolment()
    else if (data.totp_required) go('totp')
    else await finish()
  } catch (e) {
    password.value = ''
    fail(e)
  } finally {
    busy.value = ''
  }
}

async function startEnrolment() {
  const data = await post('/auth/password/totp/enroll/begin')
  enrollSecret.value = data.secret
  // Drawn here: the secret never goes to any other service.
  enrollSvg.value = await QRCode.toString(data.otpauth_uri, { type: 'svg', margin: 0, errorCorrectionLevel: 'M' })
  go('enroll')
}

async function verifyCode() {
  if (busy.value || code.value.length !== 6) return
  busy.value = 'totp'
  error.value = ''
  try {
    await post(step.value === 'enroll' ? '/auth/password/totp/enroll/complete' : '/auth/password/totp/verify', { code: code.value })
    await finish()
  } catch (e) {
    code.value = ''
    if (/sign in again/.test(e.message)) {
      password.value = ''
      step.value = 'password'
    }
    fail(e)
  } finally {
    busy.value = ''
  }
}

watch(code, value => {
  const digits = value.replace(/\D/g, '').slice(0, 6)
  if (digits !== value) code.value = digits
  else if (digits.length === 6) verifyCode()
})

function back() {
  error.value = ''
  if (step.value === 'password') step.value = 'email'
  else if (step.value === 'totp' || step.value === 'enroll') { code.value = ''; step.value = 'password' }
  else step.value = 'start'
}

watch(step, value => {
  if (value === 'email') startConditional()
  else stopConditional()
})
// Changing the email after Continue closes the password row again, like Apple's sign-in.
watch(email, () => { if (step.value === 'password') step.value = 'email' })

// A new pane's field only exists once the old one has faded out, so focus it when it appears.
watch([emailInput, codeInput], ([emailField, codeField]) => {
  if (codeField) codeField.focus()
  else if (emailField) (step.value === 'password' ? passwordInput.value : emailField)?.focus()
})
// Inside the email/password form the fields are already there.
watch(step, (value, old) => {
  if (value === 'password' && old === 'email') nextTick(() => passwordInput.value?.focus())
  else if (value === 'email' && old === 'password') nextTick(() => emailInput.value?.focus())
})

// ---- Start ----

const media = window.matchMedia('(min-width: 900px)')
const onMedia = e => { wide.value = e.matches; if (e.matches && step.value === 'qr') step.value = 'start' }

onMounted(async () => {
  media.addEventListener('change', onMedia)
  // Old links carry ?next=…: hand it to the server (which keeps it in a cookie) and come back
  // to the plain address.
  const params = new URLSearchParams(window.location.search)
  const legacyNext = params.get('next')
  if (legacyNext) {
    window.location.replace(`/auth/signin?next=${encodeURIComponent(legacyNext)}`)
    return
  }
  // Back from another address that had no session either: just the login.
  const handoffTried = params.has('handoff')
  returnTo = params.get('then')
  if (window.location.pathname !== '/login' || window.location.search) window.history.replaceState(null, '', '/login')

  try {
    const res = await fetch('/auth/passkey/me')
    if (res.ok) return leave(null)
    // Here only to sign in for another address: straight to the passkey.
    if (returnTo) nextTick(() => signInWithPasskey())
  } catch { /* stay here */ }
  try {
    const info = await begin()
    passkeyHome.value = info?.passkey_address || ''
    homeOnline = !!info?.online
  } catch { /* passkeys right here */ }
  if (!handoffTried && !returnTo && (await handOff())) return
  ready.value = true
})

// Signed in at another of the network's addresses (cloud.example.com while this is cloud.local)?
// Browsers keep sessions per name, so ask it: a quick visit there comes back signed in here, or
// back to this login if it has no session either (see auth's routes/handoff.py). The page can't
// check itself whether another address answers (its policy only lets it talk to its own), so the
// server says: on a local address, whether the home has internet; on a public one, whether this
// browser is at home and has been signed in at the local address before.
async function begin() {
  const res = await fetch('/auth/handoff/begin', { method: 'POST' })
  return res.ok ? res.json() : null
}

async function handOff() {
  try {
    const info = await begin()
    if (!info) return false
    const here = window.location.origin.toLowerCase()
    // At home and signed in at the local address before: its session may be there (e.g. from
    // signing in with no internet). Through its http page, so there's no certificate warning.
    if (info.local) {
      const host = new URL(info.local).host
      window.location.replace(`http://${host}/handoff?to=${encodeURIComponent(here)}&nonce=${encodeURIComponent(info.nonce)}`)
      return true
    }
    // On a local address with internet: the public one may have it.
    const pub = info.online && info.addresses.find(a => a.kind === 'public' && a.origin !== here)
    if (pub) {
      window.location.replace(`${pub.origin}/auth/handoff/start?to=${encodeURIComponent(here)}&nonce=${encodeURIComponent(info.nonce)}`)
      return true
    }
  } catch { /* the login it is */ }
  return false
}
</script>

<template>
  <main class="login" :class="{ wide, ready }">
    <Transition name="swap" mode="out-in">
      <div :key="split ? 'split' : 'single'" class="layout" :class="{ split }">
        <section class="column">
          <Transition name="step" mode="out-in">
            <div :key="pane" class="pane">
              <div class="top">
                <button
                  v-if="canGoBack"
                  class="icon-btn back"
                  type="button"
                  aria-label="Back"
                  @click="back"
                >
                  <Icon name="chevron-left" :size="22" :weight="2.4" />
                </button>
              </div>

              <header class="hero">
                <span v-if="pane === 'done'" class="done-mark"><Icon name="checkmark" :size="40" :weight="2.6" /></span>
                <Logo v-else :size="76" />
                <h1 class="title-1">{{ titles[step] }}</h1>
                <p class="subheadline secondary">{{ subtitles }}</p>
              </header>

              <!-- Pick how -->
              <div v-if="step === 'start'" class="stack">
                <div class="actions">
                  <button v-if="hasPasskeys" class="btn btn-prominent block" type="button" :disabled="!!busy" @click="signInWithPasskey()">
                    <Spinner v-if="busy === 'passkey'" :size="18" style="color: #fff" />
                    <Icon v-else name="passkey" :size="21" :weight="2" />
                    Continue with passkey
                  </button>
                  <button class="btn btn-glass block" type="button" @click="go('email')">
                    <Icon name="envelope" :size="21" />
                    Continue with email
                  </button>
                  <button v-if="!wide" class="btn btn-glass block" type="button" @click="go('qr')">
                    <Icon name="qrcode" :size="21" />
                    Use another device
                  </button>
                </div>
              </div>

              <!-- Email, then password in the same card -->
              <form
                v-else-if="pane === 'credentials'"
                class="stack"
                @submit.prevent="step === 'email' ? continueWithEmail() : signInWithPassword()"
              >
                <ListSection>
                  <ListRow>
                    <input
                      ref="emailInput"
                      v-model.trim="email"
                      class="row-input"
                      type="email"
                      name="username"
                      placeholder="name@example.com"
                      autocomplete="username webauthn"
                      autocapitalize="off"
                      spellcheck="false"
                      aria-label="Email"
                    />
                  </ListRow>
                  <!-- Always in the page so password managers fill both; opens after Continue. -->
                  <div class="reveal" :class="{ open: step === 'password' }" :inert="step !== 'password'">
                    <div class="reveal-inner">
                      <ListRow>
                        <PasswordInput
                          ref="passwordInput"
                          v-model="password"
                          class="row-input"
                          name="password"
                          placeholder="Password"
                          autocomplete="current-password"
                          aria-label="Password"
                        />
                      </ListRow>
                    </div>
                  </div>
                </ListSection>
                <button
                  class="btn btn-prominent block"
                  type="submit"
                  :disabled="step === 'email' ? !email : !password || !!busy"
                >
                  <Spinner v-if="busy === 'password'" :size="18" style="color: #fff" />
                  <span v-else>{{ step === 'email' ? 'Continue' : 'Sign in' }}</span>
                </button>
                <!-- Keeps its place while hidden, so nothing moves when it shows up. -->
                <button
                  v-if="hasPasskeys"
                  class="btn btn-plain block"
                  :class="{ invisible: !email.includes('@') }"
                  type="button"
                  :disabled="!!busy || !email.includes('@')"
                  @click="signInWithPasskey(email)"
                >
                  Use a passkey for this email
                </button>
                <!-- Takes the room the password row will need, so opening it doesn't shift the screen. -->
                <div class="reserve" :class="{ open: step === 'password' }" aria-hidden="true" inert>
                  <div class="reveal-inner"><ListRow><input class="row-input" tabindex="-1" /></ListRow></div>
                </div>
              </form>

              <!-- TOTP (and setting it up: the code to scan first) -->
              <div v-else-if="step === 'totp' || step === 'enroll'" class="stack">
                <template v-if="step === 'enroll'">
                  <div class="enroll-qr" v-html="enrollSvg" />
                  <p class="footnote secondary center">Can't scan it? Enter this key in the app: <code class="enroll-key">{{ enrollSecret }}</code></p>
                </template>
                <label class="code" :class="{ busy: busy === 'totp' }">
                  <input
                    ref="codeInput"
                    v-model="code"
                    inputmode="numeric"
                    autocomplete="one-time-code"
                    maxlength="6"
                    aria-label="Verification code"
                    :disabled="busy === 'totp'"
                  />
                  <span v-for="i in 6" :key="i" class="digit" :class="{ filled: code.length >= i, current: code.length === i - 1 }">
                    {{ code[i - 1] || '' }}
                  </span>
                </label>
                <div class="center-spinner"><Spinner v-if="busy === 'totp'" :size="22" /></div>
              </div>

              <!-- QR, on narrow screens -->
              <div v-else-if="step === 'qr'" class="stack">
                <QrPanel @approved="finishFromQr" />
              </div>

              <!-- Signed in: keep it? -->
              <div v-else class="stack">
                <ListSection>
                  <ListRow title="Keep me signed in">
                    <template #trailing><Toggle v-model="remember" label="Keep me signed in" :disabled="step === 'leaving'" /></template>
                  </ListRow>
                  <template #footer>
                    {{ remember
                      ? "You'll stay signed in for 30 days after your last visit. Turn this off on a shared computer."
                      : "You'll be signed out when you close the browser or after 12 hours without using it." }}
                  </template>
                </ListSection>
                <button class="btn btn-prominent block" type="button" :disabled="!!busy || step === 'leaving'" @click="leave(remember)">
                  <Spinner v-if="busy === 'continue' || step === 'leaving'" :size="18" style="color: #fff" />
                  <span v-else>Continue</span>
                </button>
              </div>

              <p v-if="error" class="error footnote" :class="{ shake: shaking }" role="alert">
                <Icon name="warning" :size="16" :weight="2" />
                {{ error }}
              </p>
              <p v-if="passkeyHome && (step === 'start' || step === 'email' || step === 'password')" class="footnote secondary passkey-note">
                Passkeys for this network belong to {{ passkeyHost }}: signing in with one takes you there for a moment and back. If that address isn't working, use your email and password.
              </p>
            </div>
          </Transition>
        </section>

        <aside v-if="split" class="qr-side">
          <h2 class="title-3">Sign in with your iPhone</h2>
          <QrPanel @approved="finishFromQr" />
        </aside>
      </div>
    </Transition>

    <footer class="legal footnote tertiary">
      Made by <a href="https://www.migueltaibo.com" target="_blank" rel="noopener">Miguel Taibo</a>
    </footer>
  </main>
</template>

<style>
/* The login is one screen: no page scroll and no rubber-band bounce. */
html, body { height: 100%; overflow: hidden; overscroll-behavior: none; }
</style>

<style scoped>
.enroll-qr {
  width: 176px;
  height: 176px;
  margin: 0 auto;
  padding: 12px;
  border-radius: 16px;
  background: #fff;
}
.enroll-qr :deep(svg) { width: 100%; height: 100%; display: block; }
.enroll-key { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; word-break: break-all; user-select: all; }
.center { text-align: center; }
.login {
  height: 100dvh;
  /* Only a screen too short for the form scrolls, inside the page and without bouncing. */
  overflow-y: auto;
  overscroll-behavior: none;
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: env(safe-area-inset-top) 20px env(safe-area-inset-bottom);
  opacity: 0;
  transition: opacity 0.3s;
}
.login.ready { opacity: 1; }

.layout {
  flex: 1;
  width: 100%;
  max-width: 420px;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  gap: 0;
  padding: 12px 0 32px;
}
.wide .layout { align-items: center; }
.layout.split { max-width: 920px; gap: 72px; }

.column { width: 100%; max-width: 420px; display: flex; flex-direction: column; }
.top { height: 56px; display: flex; align-items: center; }
.wide .top { height: 44px; }

.pane { display: flex; flex-direction: column; }
.hero { display: flex; flex-direction: column; align-items: center; text-align: center; gap: 10px; margin: 8px 0 30px; }
.hero h1 { margin-top: 12px; }
.hero p { max-width: 340px; overflow-wrap: anywhere; }
.done-mark {
  width: 76px;
  height: 76px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  color: #fff;
  background: var(--green);
  animation: pop 0.5s var(--spring);
}
@keyframes pop { from { transform: scale(0.6); opacity: 0; } }

.stack { display: flex; flex-direction: column; gap: 14px; }
.stack > .section { margin: 8px 0 0; }
.actions { display: flex; flex-direction: column; gap: 12px; }

.qr-side {
  width: 380px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 22px;
  padding: 36px 28px 30px;
  border-radius: 34px;
  background: var(--cell);
}

.pane { position: relative; }
/* Floats under the pane, so showing it never moves anything else. */
.error {
  position: absolute;
  top: 100%;
  left: 0;
  right: 0;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  gap: 6px;
  margin-top: 4px;
  color: var(--red);
  text-align: center;
}
.error .icon { flex-shrink: 0; margin-top: 1px; }
.passkey-note { text-align: center; margin: 14px 8px 0; line-height: 1.4; }

/* Password row: opens under the email inside the same card. */
.reveal { display: grid; grid-template-rows: 0fr; transition: grid-template-rows 0.32s var(--ease); }
.reveal.open { grid-template-rows: 1fr; }
.reveal-inner { min-height: 0; overflow: hidden; }
.reveal-inner .row {
  opacity: 0;
  transition: opacity 0.2s;
}
.reveal.open .reveal-inner .row { opacity: 1; transition-delay: 0.08s; }
.reveal-inner .row::before {
  content: "";
  position: absolute;
  top: 0;
  right: 0;
  left: 20px;
  height: 0.5px;
  background: var(--separator);
}
.reserve { display: grid; grid-template-rows: 1fr; margin-top: -14px; visibility: hidden; transition: grid-template-rows 0.32s var(--ease); }
.reserve.open { grid-template-rows: 0fr; }
.invisible { visibility: hidden; }

.code { position: relative; display: grid; grid-template-columns: repeat(6, 1fr); gap: 8px; cursor: text; }
.code input { position: absolute; inset: 0; opacity: 0; font-size: 16px; caret-color: transparent; }
.digit {
  height: 60px;
  display: grid;
  place-items: center;
  border-radius: 14px;
  background: var(--cell);
  font-family: var(--font-rounded);
  font-size: 28px;
  font-weight: 600;
  box-shadow: inset 0 0 0 1.5px transparent;
  transition: box-shadow 0.2s;
}
.code:focus-within .digit.current { box-shadow: inset 0 0 0 2px var(--accent); }
.code.busy .digit { opacity: 0.5; }
.center-spinner { height: 24px; display: grid; place-items: center; }

.legal { padding: 12px 0 18px; }
.legal a { color: var(--label-2); text-decoration: none; font-weight: 500; transition: color 0.2s; }
.legal a:hover { color: var(--accent); }

/* Moving between steps: the old one fades out quickly, the new one rises in. */
.step-enter-active { transition: opacity 0.28s var(--ease), transform 0.34s var(--ease); }
.step-leave-active { transition: opacity 0.14s ease-in; }
.step-enter-from { opacity: 0; transform: translateY(10px); }
.step-leave-to { opacity: 0; }
/* Leaving or reaching the two-column start screen: the whole layout crossfades instead of jumping. */
.swap-enter-active { transition: opacity 0.3s var(--ease), transform 0.34s var(--ease); }
.swap-leave-active { transition: opacity 0.16s ease-in; }
.swap-enter-from { opacity: 0; transform: scale(0.985); }
.swap-leave-to { opacity: 0; }
/* The inner step transition stays still while the whole layout swaps. */
.swap-enter-active .step-enter-active, .swap-leave-active .step-leave-active { transition: none; }
@media (prefers-reduced-motion: reduce) {
  .step-enter-active, .swap-enter-active { transition: opacity 0.2s; }
  .step-enter-from, .swap-enter-from { transform: none; }
}
</style>
