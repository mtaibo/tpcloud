<script setup>
import { computed, onMounted, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import { api, signOut } from '@ui/api.js'
import { ask, confirmDestructive, toast } from '@ui/dialog.js'
import { ago, initials } from '@ui/format.js'
import { lang, t } from '@ui/i18n.js'
import DeviceArt from '../components/DeviceArt.vue'
import { store } from '../store.js'

// The whole account on one page, in plain words. What's technical about the server stays folded at
// the end, and every panel leads to its own screen for the details.
const SHOWN = 3
const profile = computed(() => store.profile)
const admin = computed(() => profile.value.is_admin)

// ---- Devices ----
const devices = computed(() => profile.value.sessions.slice(0, SHOWN))
const more = computed(() => profile.value.sessions.length - devices.value.length)
const nameOf = s => s.name || s.device?.label || s.device_info || t('Unknown device', 'Dispositivo desconocido')
const seen = s => (s.current ? t('You’re here', 'Estás aquí') : Date.now() - new Date(s.last_seen_at) < 300000 ? t('Right now', 'Ahora mismo') : ago(s.last_seen_at))

async function close(s) {
  if (!(await confirmDestructive(t(`Log out ${nameOf(s)}?`, `¿Cerrar la sesión de ${nameOf(s)}?`), t('It will have to sign in again to get in.', 'Tendrá que volver a iniciar sesión para entrar.'), t('Log out', 'Cerrar sesión')))) return
  try {
    await api(`/auth/account/session/${s.id}`, { method: 'DELETE' })
    await store.reload()
    toast(t('Session logged out', 'Sesión cerrada'))
  } catch (e) { toast(e.message, 'warning') }
}

// ---- How safe it is ----
const keys = computed(() => profile.value.passkeys)
const safe = computed(() => !profile.value.has_password || profile.value.totp_enabled)
const safety = computed(() => {
  if (!safe.value) return t('Your password alone has no second step yet. Turn on the code to keep others out.', 'Tu contraseña aún no tiene un segundo paso. Activa el código para que no baste con ella.')
  if (!keys.value.length) return t('Nobody gets in with the password alone: it also takes the code from your phone.', 'Nadie entra solo con la contraseña: también hace falta el código de tu móvil.')
  return profile.value.has_password
    ? t('You get in with your fingerprint or face, and the password alone isn’t enough for anybody.', 'Entras con tu huella o tu cara, y a nadie le basta con la contraseña.')
    : t('You get in with your fingerprint or face. There’s no password to steal.', 'Entras con tu huella o tu cara. No hay contraseña que robar.')
})
const keyNames = computed(() => keys.value.slice(0, 3).map(k => k.device_name).join(', ') || t('None yet', 'Ninguna todavía'))

// ---- The server, for admins ----
const host = ref(null)
const overview = ref(null)
const disk = ref(null)
const size = bytes => (bytes >= 1e12 ? `${(bytes / 1e12).toFixed(1)} TB` : `${Math.round(bytes / 1e9)} GB`)
const space = computed(() => {
  const s = disk.value || overview.value?.files?.space
  return s ? { free: s.free, total: s.total ?? s.used + s.free, used: 1 - s.free / (s.total ?? s.used + s.free) } : null
})
const backup = computed(() => {
  const b = overview.value?.backup
  if (!b) return null
  if (!b.dir) return { text: t('Backups are off', 'No se hacen copias'), sub: t('Choose a folder for them in the server’s settings', 'Elige una carpeta en los ajustes del servidor') }
  if (b.running) return { text: t('Backing up now', 'Haciendo una copia'), sub: t('It takes a moment', 'Tarda un momento') }
  if (!b.last) return { text: t('No backup yet', 'Aún no hay ninguna copia'), sub: t('The first one is tonight', 'La primera se hace esta noche'), can: true }
  const when = ago(b.last.at * 1000)
  return b.last.ok ? { text: t(`Last backup ${when}`, `Última copia ${when}`), sub: t('One every night, by itself', 'Se hace sola cada noche'), can: true } : { text: t(`The backup failed ${when}`, `La copia falló ${when}`), sub: b.last.detail, can: true, bad: true }
})
async function backUp() {
  try {
    await api('/auth/admin/host/backup', { method: 'POST' })
    toast(t('Backing up…', 'Haciendo la copia…'))
    setTimeout(loadServer, 1500)
  } catch (e) { toast(e.message, 'warning') }
}
async function loadServer() {
  if (store.me.modules?.includes('store')) api('/store/api/files/disk').then(d => { disk.value = d }).catch(() => {})
  if (!admin.value) return
  try {
    host.value = await api('/auth/admin/host')
    if (host.value.can_manage) overview.value = await api('/auth/admin/host/overview')
  } catch { /* its panels stay away; the server's own screen says why */ }
}
const advanced = computed(() => [
  { to: '/server', icon: 'server', text: t('Server', 'Servidor'), sub: t('Addresses, certificate, updates and what’s running', 'Direcciones, certificado, actualizaciones y qué está en marcha') },
  overview.value && { to: '/server/settings', icon: 'pencil', text: t('Server settings', 'Ajustes del servidor'), sub: t('Its name, how it’s reached and its modules', 'Su nombre, cómo se llega a él y sus módulos') },
  { to: '/all-sessions', icon: 'network', text: t('Everyone’s sessions', 'Sesiones de todos'), sub: t('Who’s signed in, and where', 'Quién está dentro, y desde dónde') },
].filter(Boolean))

async function leave() {
  const ok = await ask({
    title: t('Log out?', '¿Cerrar sesión?'),
    message: t('You’ll have to sign in again on this browser.', 'Tendrás que volver a iniciar sesión en este navegador.'),
    actions: [{ label: t('Cancel', 'Cancelar'), role: 'cancel', value: false }, { label: t('Log out', 'Cerrar sesión'), role: 'destructive', value: true }],
  })
  if (ok) signOut()
}
onMounted(loadServer)
</script>

<template>
  <div class="overview">
    <section class="pane who">
      <span class="avatar">{{ initials(profile.display_name) }}</span>
      <div><h1>{{ profile.display_name }}</h1><p>{{ profile.email }}</p></div>
      <router-link to="/profile" class="btn btn-bordered">{{ t('Edit profile', 'Editar perfil') }}</router-link>
    </section>

    <div class="pair">
      <section class="pane block">
        <header><h2>{{ t('Your devices', 'Tus dispositivos') }}</h2><router-link to="/sessions">{{ more > 0 ? t(`${more} more`, `${more} más`) : t('Details', 'Detalles') }}</router-link></header>
        <div class="devices">
          <div v-for="s in devices" :key="s.id">
            <router-link :to="`/sessions/${s.id}`"><DeviceArt :kind="s.device?.kind" /><b>{{ nameOf(s) }}</b></router-link>
            <small>{{ seen(s) }}</small>
            <button v-if="!s.current" type="button" @click="close(s)">{{ t('Log out', 'Cerrar sesión') }}</button>
          </div>
        </div>
      </section>
      <router-link to="/security" class="safe" :class="{ weak: !safe }">
        <Icon name="shield" :size="230" :weight="1.2" />
        <h2>{{ safe ? t('Your account is well protected', 'Tu cuenta está bien protegida') : t('Your account could be safer', 'Tu cuenta podría estar más segura') }}</h2>
        <p>{{ safety }}</p>
      </router-link>
    </div>

    <div class="pair">
      <section class="pane block">
        <header><h2>{{ t('How you get in', 'Cómo entras') }}</h2></header>
        <div class="line"><div>{{ t('Fingerprint or face', 'Huella o cara') }}<small>{{ keyNames }}</small></div><router-link to="/security" class="btn btn-bordered">{{ keys.length ? t('Manage', 'Gestionar') : t('Add', 'Añadir') }}</router-link></div>
        <div class="line"><div>{{ t('Password', 'Contraseña') }}<small>{{ profile.has_password ? t('You can also get in with it', 'También puedes entrar con ella') : t('You don’t have one', 'No tienes') }}</small></div><router-link to="/security" class="btn btn-bordered">{{ profile.has_password ? t('Change', 'Cambiar') : t('Create', 'Crear') }}</router-link></div>
        <div class="line"><div>{{ t('A code besides the password', 'Un código además de la contraseña') }}<small>{{ profile.totp_enabled ? t('On', 'Activado') : t('Off', 'Desactivado') }}</small></div><router-link to="/security" class="btn btn-bordered">{{ profile.totp_enabled ? t('Manage', 'Gestionar') : t('Turn on', 'Activar') }}</router-link></div>
        <div class="line"><div>{{ t('What’s happened lately', 'Qué ha pasado últimamente') }}<small>{{ t('Sign-ins and failed tries', 'Entradas e intentos fallidos') }}</small></div><router-link to="/activity" class="btn btn-bordered">{{ t('See', 'Ver') }}</router-link></div>
      </section>

      <section class="pane block">
        <header><h2>{{ space ? t(`${size(space.free)} free`, `Quedan ${size(space.free)} libres`) : t('Preferences', 'Preferencias') }}</h2></header>
        <template v-if="space">
          <div class="disk"><i :class="{ full: space.used > 0.9 }" :style="{ width: `${space.used * 100}%` }" /></div>
          <p class="note">{{ t(`${size(space.total - space.free)} used of ${size(space.total)}`, `${size(space.total - space.free)} ocupados de ${size(space.total)}`) }}</p>
        </template>
        <div v-if="backup" class="line"><div :class="{ bad: backup.bad }">{{ backup.text }}<small>{{ backup.sub }}</small></div><button v-if="backup.can" type="button" class="btn btn-bordered" @click="backUp">{{ t('Make another', 'Hacer otra') }}</button></div>
        <div class="line"><div>{{ t('Language', 'Idioma') }}<small>{{ lang === 'es' ? 'Español' : 'English' }}</small></div><router-link to="/language" class="btn btn-bordered">{{ t('Change', 'Cambiar') }}</router-link></div>
        <div class="line"><div>{{ t('This browser', 'Este navegador') }}<small>{{ t('You’re signed in', 'Tienes la sesión iniciada') }}</small></div><button type="button" class="btn btn-bordered" @click="leave">{{ t('Log out', 'Cerrar sesión') }}</button></div>
      </section>
    </div>

    <section v-if="admin" class="pane block server">
      <div class="line"><div>{{ t('People in this TPCloud', 'Personas en este TPCloud') }}<small>{{ t('Invite someone or change what they can do', 'Invita a alguien o cambia lo que puede hacer') }}</small></div><router-link to="/users" class="btn btn-bordered">{{ t('Manage', 'Gestionar') }}</router-link></div>
      <div v-if="host" class="line"><div>TPCloud {{ host.version }}<small>{{ host.available ? t(`Version ${host.latest} is out`, `Ya está la versión ${host.latest}`) : t('The latest version', 'Tienes la última versión') }}</small></div><router-link v-if="host.available" to="/server" class="btn btn-prominent">{{ t('Update', 'Actualizar') }}</router-link></div>
      <details>
        <summary>{{ t('Advanced server options', 'Opciones avanzadas del servidor') }}<Icon name="chevron-down" :size="18" /></summary>
        <router-link v-for="a in advanced" :key="a.to" :to="a.to" class="line"><Icon :name="a.icon" :size="20" /><div>{{ a.text }}<small>{{ a.sub }}</small></div><Icon name="chevron-right" :size="17" /></router-link>
      </details>
    </section>
  </div>
</template>

<style scoped>
.overview { display: flex; flex-direction: column; gap: 16px; max-width: 1272px; margin: 0 auto; padding: 4px 16px 40px; }
.pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.block { padding: 22px 24px; }
.block > header { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; }
h2 { flex: 1; font-size: 21px; line-height: 1.2; font-weight: 600; letter-spacing: -0.015em; }
.block > header a { margin: -6px -10px; padding: 6px 10px; border-radius: 999px; font-size: 15px; font-weight: 500; color: var(--accent); }
.block > header a:hover { background: var(--fill-3); }
.btn { min-height: 38px; padding: 0 17px; font-size: 15px; white-space: nowrap; }
small { display: block; font-size: 14px; color: var(--label-2); }

.who { display: flex; align-items: center; gap: 20px; padding: 24px; }
.who > div { flex: 1; min-width: 0; }
.who .avatar { width: 72px; height: 72px; font-size: 28px; }
.who h1 { font-size: 32px; line-height: 1.1; font-weight: 600; letter-spacing: -0.03em; overflow-wrap: anywhere; }
.who p { margin-top: 4px; color: var(--label-2); overflow-wrap: anywhere; }

.devices { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; padding-top: 8px; text-align: center; }
.devices svg { display: block; max-width: 100%; margin: 0 auto 12px; }
.devices b { display: block; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.devices button { margin-top: 6px; padding: 5px 10px; border-radius: 999px; font-size: 14px; font-weight: 500; color: var(--accent); }
.devices button:hover { background: var(--fill-3); }
.safe { position: relative; isolation: isolate; display: flex; flex-direction: column; justify-content: flex-end; min-height: 220px; padding: 24px; overflow: hidden; border-radius: var(--radius-card); background: var(--accent); color: var(--on-accent); }
.safe .icon { position: absolute; right: -34px; top: -38px; z-index: -1; opacity: 0.16; }
.safe h2 { flex: none; max-width: 16ch; font-size: 28px; line-height: 1.1; letter-spacing: -0.025em; }
.safe p { max-width: 44ch; margin-top: 8px; opacity: 0.9; text-wrap: pretty; }
.safe.weak { background: var(--orange); }

.line { display: flex; align-items: center; gap: 14px; padding: 12px 0; }
.line + .line { border-top: 1px solid var(--separator); }
.line > div { flex: 1; min-width: 0; font-weight: 500; }
.line small { font-weight: 400; overflow: hidden; text-overflow: ellipsis; }
.line .bad { color: var(--red); }
.line > .icon { flex-shrink: 0; color: var(--label-2); }
.disk { height: 12px; margin-top: 2px; overflow: hidden; border-radius: 6px; background: var(--fill-3); }
.disk i { display: block; height: 100%; border-radius: 6px; background: var(--accent); }
.disk i.full { background: var(--orange); }
.note { margin: 9px 0 8px; font-size: 14px; color: var(--label-2); }
.server { padding-top: 12px; padding-bottom: 12px; }
details { border-top: 1px solid var(--separator); }
summary { display: flex; align-items: center; justify-content: space-between; padding: 16px 0; font-weight: 500; cursor: pointer; list-style: none; }
summary::-webkit-details-marker { display: none; }
summary .icon { color: var(--label-2); transition: transform 0.2s; }
details[open] summary .icon { transform: rotate(180deg); }

@media (max-width: 900px) { .pair { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 767px) {
  .overview { gap: 12px; padding: 4px 12px 24px; }
  .pair { gap: 12px; }
  .block { padding: 18px; }
  .who { flex-wrap: wrap; gap: 14px; padding: 18px; }
  .who .avatar { width: 56px; height: 56px; font-size: 22px; }
  .who h1 { font-size: 26px; }
  .who .btn { width: 100%; }
}
</style>
