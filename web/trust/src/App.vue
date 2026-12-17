<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import Logo from '@ui/Logo.vue'
import Spinner from '@ui/Spinner.vue'
import { t } from '@ui/i18n.js'

// What a browser gets at http://<name>.local (typing «cloud.local» opens plain http): instead of
// the gateway sending it to https, where the browser would warn until this device trusts the
// host's own certificate authority, this page. If the device trusts it already, it moves on to
// https straight away; if not, it shows how to trust it once, for this system, and keeps checking
// until it does. The apps never need any of this: they trust the host by themselves.

const network = ref(null)
const state = ref('checking') // checking · untrusted
const recheck = ref(false)
let timer = null

const secure = `https://${location.host}${location.pathname}${location.search}${location.hash}`

// A request to the same name over https only gets through when this device trusts the host's
// authority: `no-cors` because only whether it connects matters, not what it says.
// Some browsers (Safari) never settle that request while the certificate isn't trusted, so it
// gets a few seconds and counts as «not trusted» after that.
async function trusted() {
  const stop = new AbortController()
  const timer = setTimeout(() => stop.abort(), 4000)
  try {
    await fetch(`https://${location.host}/.well-known/tpcloud`, { mode: 'no-cors', cache: 'no-store', signal: stop.signal })
    return true
  } catch {
    return false
  } finally {
    clearTimeout(timer)
  }
}

async function check() {
  if (await trusted()) {
    location.replace(secure)
    return
  }
  state.value = 'untrusted'
  recheck.value = false
  clearTimeout(timer)
  timer = setTimeout(check, 3000)
}

async function again() {
  recheck.value = true
  await check()
}

const ua = navigator.userAgent
const os = (() => {
  if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return 'ios'
  if (/Android/.test(ua)) return 'android'
  if (/Macintosh|Mac OS X/.test(ua)) return 'mac'
  if (/Windows/.test(ua)) return 'windows'
  return 'linux'
})()
const firefox = /Firefox\//.test(ua)
const name = computed(() => network.value?.name || location.hostname)

const download = computed(() => (os === 'ios' || os === 'mac'
  ? { href: '/auth/network/ca.mobileconfig', label: t('Download the profile', 'Descargar el perfil') }
  : { href: '/auth/network/ca.crt', label: t('Download the certificate', 'Descargar el certificado') }))

const steps = computed(() => {
  const n = name.value
  if (os === 'ios') return [
    t('Tap «Download the profile» and allow it.', 'Toca «Descargar el perfil» y permítelo.'),
    t('Open Settings → Profile Downloaded → Install.', 'Abre Ajustes → Perfil descargado → Instalar.'),
    t(`Settings → General → About → Certificate Trust Settings: turn on «${n}».`, `Ajustes → General → Información → Ajustes de confianza de certificados: activa «${n}».`),
    t('Come back here: it opens by itself.', 'Vuelve aquí: se abre solo.'),
  ]
  if (os === 'mac') return [
    t('Click «Download the profile».', 'Pulsa «Descargar el perfil».'),
    t('System Settings → General → Device Management (or Privacy & Security → Profiles): open it and click Install.', 'Ajustes del Sistema → General → Gestión de dispositivos (o Privacidad y seguridad → Perfiles): ábrelo y pulsa Instalar.'),
    // A profile installed by hand trusts the certificate for everything but websites: only device
    // management can do that part, as with the iPhone's «full trust» switch.
    t('Keychain Access → System → Certificates: double-click «Caddy Local Authority», open Trust and set Secure Sockets Layer (SSL) to «Always Trust».', 'Acceso a Llaveros → Sistema → Certificados: haz doble clic en «Caddy Local Authority», abre Confiar y pon Secure Sockets Layer (SSL) en «Confiar siempre».'),
    t('Come back here: it opens by itself.', 'Vuelve aquí: se abre solo.'),
  ]
  if (os === 'android') return [
    t('Tap «Download the certificate».', 'Toca «Descargar el certificado».'),
    t('Settings → Security → Encryption & credentials → Install a certificate → CA certificate, and pick tpcloud-ca.crt.', 'Ajustes → Seguridad → Cifrado y credenciales → Instalar un certificado → Certificado de CA, y elige tpcloud-ca.crt.'),
    t('Come back here: it opens by itself.', 'Vuelve aquí: se abre solo.'),
  ]
  if (firefox) return [
    t('Click «Download the certificate».', 'Pulsa «Descargar el certificado».'),
    t('Firefox → Settings → Privacy & Security → Certificates → View Certificates → Authorities → Import, and tick «Trust this CA to identify websites».', 'Firefox → Ajustes → Privacidad y seguridad → Certificados → Ver certificados → Autoridades → Importar, y marca «Confiar en esta CA para identificar sitios web».'),
    t('Come back here: it opens by itself.', 'Vuelve aquí: se abre solo.'),
  ]
  if (os === 'windows') return [
    t('Click «Download the certificate» and open it.', 'Pulsa «Descargar el certificado» y ábrelo.'),
    t('Install Certificate → Current User → Place all certificates in: Trusted Root Certification Authorities → Finish → Yes.', 'Instalar certificado → Usuario actual → Colocar todos los certificados en: Entidades de certificación raíz de confianza → Finalizar → Sí.'),
    t('Close the browser and open this page again.', 'Cierra el navegador y vuelve a abrir esta página.'),
  ]
  return [
    t('Click «Download the certificate».', 'Pulsa «Descargar el certificado».'),
    t('Settings → Privacy and security → Security → Manage certificates → Authorities → Import, and tick «Trust this certificate for identifying websites».', 'Configuración → Privacidad y seguridad → Seguridad → Gestionar certificados → Autoridades → Importar, y marca «Confiar en este certificado para identificar sitios web».'),
    t('Come back here: it opens by itself.', 'Vuelve aquí: se abre solo.'),
  ]
})

// http://<name>.local/handoff?to=<public>&nonce=…: the public address's login page, finding this
// browser at home and once signed in here, asks for its session. Over plain http so there's no
// certificate warning on the way: if this device trusts the host, on to https to fetch the session
// (auth's routes/handoff.py); if not, it can't have a session here, so back to that login.
const handoff = location.pathname === '/handoff' ? new URLSearchParams(location.search) : null

onMounted(async () => {
  if (handoff) {
    const to = handoff.get('to') || ''
    const nonce = handoff.get('nonce') || ''
    if (await trusted()) {
      location.replace(`https://${location.host}/auth/handoff/start?to=${encodeURIComponent(to)}&nonce=${encodeURIComponent(nonce)}`)
    } else if (/^https:\/\/[^/]+$/.test(to)) {
      // Only ever redirect back to one of this network's own addresses (no open redirect).
      try {
        const card = await (await fetch('/auth/network', { cache: 'no-store' })).json()
        const targetOrigin = new URL(to).origin
        if (card?.addresses?.some(a => new URL(a.url).origin === targetOrigin)) {
          location.replace(`${targetOrigin}/login?handoff=none`)
        }
      } catch { /* refuse unknown target */ }
    }
    return
  }
  fetch('/auth/network', { cache: 'no-store' }).then(r => (r.ok ? r.json() : null)).then(n => { network.value = n }).catch(() => {})
  await check()
  document.addEventListener('visibilitychange', onVisible)
})
onBeforeUnmount(() => {
  clearTimeout(timer)
  document.removeEventListener('visibilitychange', onVisible)
})
function onVisible() {
  if (document.visibilityState === 'visible') check()
}
</script>

<template>
  <main class="trust">
    <div class="trust-card">
      <Logo :size="72" />
      <template v-if="state === 'checking'">
        <h1 class="title-1">{{ name }}</h1>
        <p class="body secondary"><Spinner :size="15" /> {{ t('Opening it securely…', 'Abriéndolo de forma segura…') }}</p>
      </template>
      <template v-else>
        <h1 class="title-1">{{ t(`Trust ${name} on this device`, `Confía en ${name} en este dispositivo`) }}</h1>
        <p class="body secondary lead">
          {{ t('Your TPCloud has a certificate of its own for your home network. Trust it once on this device and its pages open securely, with no warnings.', 'Tu TPCloud tiene un certificado propio para tu red de casa. Confía en él una vez en este dispositivo y sus páginas se abren de forma segura, sin avisos.') }}
        </p>
        <a class="btn btn-prominent block medium" :href="download.href">{{ download.label }}</a>
        <ol class="steps">
          <li v-for="(s, i) in steps" :key="i"><span class="num">{{ i + 1 }}</span><span>{{ s }}</span></li>
        </ol>
        <button class="btn btn-glass block medium" type="button" :disabled="recheck" @click="again">
          <Spinner v-if="recheck" :size="15" /> {{ t('I\'ve done it', 'Ya lo he hecho') }}
        </button>
        <p class="footnote secondary note">
          {{ t('It only lets this device check that it\'s talking to your TPCloud: it can\'t see or change anything else. The TPCloud apps don\'t need it.', 'Solo permite a este dispositivo comprobar que habla con tu TPCloud: no ve ni cambia nada más. Las apps de TPCloud no lo necesitan.') }}
        </p>
      </template>
    </div>
  </main>
</template>

<style scoped>
.trust { min-height: 100svh; display: grid; place-items: center; padding: 32px 16px; box-sizing: border-box; }
.trust-card { width: 100%; max-width: 460px; display: flex; flex-direction: column; align-items: center; text-align: center; gap: 14px; }
.trust-card h1 { margin: 10px 0 0; overflow-wrap: anywhere; }
.trust-card p { margin: 0; display: inline-flex; align-items: center; gap: 8px; justify-content: center; }
.lead { margin-bottom: 8px !important; }
.steps { list-style: none; margin: 8px 0; padding: 14px 16px; width: 100%; box-sizing: border-box; text-align: left; display: flex; flex-direction: column; gap: 12px; background: var(--cell); border-radius: 14px; }
.steps li { display: flex; gap: 12px; align-items: flex-start; line-height: 1.35; }
.num { flex: 0 0 auto; width: 24px; height: 24px; border-radius: 50%; background: var(--accent); color: #fff; font-size: 13px; font-weight: 600; display: grid; place-items: center; margin-top: 1px; }
.note { max-width: 400px; margin-top: 4px !important; }
.btn { gap: 8px; text-decoration: none; }
</style>
