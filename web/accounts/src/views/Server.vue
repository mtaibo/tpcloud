<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import ListSection from '@ui/ListSection.vue'
import ListRow from '@ui/ListRow.vue'
import Spinner from '@ui/Spinner.vue'
import { api } from '@ui/api.js'
import { ask, toast } from '@ui/dialog.js'
import { ago } from '@ui/format.js'
import Page from '../components/Page.vue'
import { t } from '@ui/i18n.js'

// The host at a glance, for admins: its addresses, what's running, space, backups and version,
// with the update and the settings one tap away. Everything comes from the host's supervisor
// through auth (/auth/admin/host/overview); updating goes through /auth/admin/host/update.

const host = ref(null)       // version, latest, update state (works on any server)
const overview = ref(null)   // the rest (only when the tpcloud command runs it)
const busy = ref(false)
const error = ref('')
let timer = null

const STEPS = {
  checking: t('Looking for the new version…', 'Buscando la versión nueva…'),
  downloading: t('Downloading…', 'Descargando…'),
  installing: t('Installing and restarting…', 'Instalando y reiniciando…'),
}
const updating = computed(() => !!host.value?.update && host.value.update.state in STEPS)

async function load() {
  try {
    host.value = await api('/auth/admin/host')
    if (host.value.can_manage) overview.value = await api('/auth/admin/host/overview')
    error.value = ''
  } catch (e) {
    // While it restarts the server doesn't answer: keep waiting.
    if (!updating.value) error.value = e.message
  }
  clearTimeout(timer)
  // Live while updating; otherwise every 10 s, so processes and backups stay current.
  timer = setTimeout(load, updating.value ? 1500 : 10000)
}

async function check() {
  busy.value = true
  try {
    await api('/auth/admin/host/check', { method: 'POST' })
    await new Promise(r => setTimeout(r, 2500))
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function update() {
  const ok = await ask({
    title: t(`Update to TPCloud ${host.value.latest}?`, `¿Actualizar a TPCloud ${host.value.latest}?`),
    message: t('Everything stops for a few seconds while it restarts. Nothing is lost.', 'Todo se para unos segundos mientras se reinicia. No se pierde nada.'),
    actions: [
      { label: t('Cancel', 'Cancelar'), role: 'cancel', value: false },
      { label: t('Update', 'Actualizar'), value: true },
    ],
  })
  if (!ok) return
  busy.value = true
  try {
    await api('/auth/admin/host/update', { method: 'POST' })
    host.value = { ...host.value, update: { state: 'checking' } }
    load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function renewCa() {
  const limited = overview.value?.local_ca?.limited
  const ok = await ask({
    title: limited ? t('Renew the certificate at home?', '¿Renovar el certificado de casa?') : t('Limit the certificate at home to your network?', '¿Limitar el certificado de casa a tu red?'),
    message: t(
      'The server makes a new certificate that can only vouch for names at home (.local and the like), and restarts with it for a few seconds. Devices that trusted the old one show the trust page again once; the TPCloud apps take the new one by themselves.',
      'El servidor crea un certificado nuevo que solo sirve para nombres de casa (.local y parecidos) y se reinicia con él unos segundos. Los dispositivos que confiaban en el anterior verán la página de confianza otra vez; las apps de TPCloud cogen el nuevo solas.',
    ),
    actions: [
      { label: t('Cancel', 'Cancelar'), role: 'cancel', value: false },
      { label: limited ? t('Renew', 'Renovar') : t('Limit it', 'Limitarlo'), value: true },
    ],
  })
  if (!ok) return
  try {
    await api('/auth/admin/host/renew-ca', { method: 'POST' })
    toast(t('Restarting with the new certificate…', 'Reiniciando con el certificado nuevo…'))
    setTimeout(load, 6000)
  } catch (e) {
    toast(e.message, 'warning')
  }
}

async function backupNow() {
  try {
    await api('/auth/admin/host/backup', { method: 'POST' })
    toast(t('Backing up…', 'Haciendo la copia…'))
    setTimeout(load, 1500)
  } catch (e) {
    toast(e.message, 'warning')
  }
}

const updateStatus = computed(() => {
  const h = host.value
  if (!h) return ''
  const u = h.update
  if (u?.state === 'done') return t(`Updated to ${u.detail}.`, `Actualizado a ${u.detail}.`)
  if (u?.state === 'failed') return t(`The update failed: ${u.detail}`, `La actualización falló: ${u.detail}`)
  if (h.available) return t(`TPCloud ${h.latest} is out.`, `Ya está TPCloud ${h.latest}.`)
  return t('This is the latest version.', 'Es la versión más reciente.')
})

const KINDS = {
  local: { label: t('At home', 'En casa'), icon: 'house', tint: 'green' },
  tailscale: { label: 'Tailscale', icon: 'network', tint: 'indigo' },
  public: { label: t('Anywhere', 'Desde fuera'), icon: 'globe', tint: 'blue' },
}
const here = window.location.host

const down = computed(() => (overview.value?.processes || []).filter(p => !p.running))
const health = computed(() => {
  if (!overview.value) return ''
  if (!down.value.length) return t('Everything is running', 'Todo funciona')
  return t(`${down.value.map(p => p.name).join(', ')} stopped`, `${down.value.map(p => p.name).join(', ')} parado`)
})

function size(bytes) {
  if (bytes == null) return ''
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let n = bytes
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++ }
  return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${units[i]}`
}
const space = computed(() => overview.value?.files?.space)
const usedPart = computed(() => (space.value ? 1 - space.value.free / space.value.total : 0))

const backupLine = computed(() => {
  const b = overview.value?.backup
  if (!b) return ''
  if (!b.dir) return t('Off', 'Desactivadas')
  if (b.running) return t('Backing up now…', 'Haciendo una copia ahora…')
  if (!b.last) return t('None yet', 'Ninguna todavía')
  const when = ago(new Date(b.last.at * 1000).toISOString())
  return b.last.ok ? t(`Last one ${when}`, `La última ${when}`) : t(`Failed ${when}`, `Falló ${when}`)
})

function uptime(since) {
  if (!since) return ''
  return ago(new Date(since * 1000).toISOString())
}

onMounted(load)
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <Page :title="t('Server', 'Servidor')" :subtitle="host ? `TPCloud ${host.version}` : ''">
    <div v-if="!host && !error" class="center"><Spinner :size="26" /></div>
    <template v-else-if="host">
      <div v-if="overview" class="hero">
        <span class="dot" :class="{ bad: down.length }" />
        <div>
          <h2 class="title-2">{{ overview.name || t('Your server', 'Tu servidor') }}</h2>
          <p class="subheadline secondary">{{ health }} · TPCloud {{ host.version }}</p>
        </div>
      </div>

      <ListSection v-if="overview" :header="t('Addresses', 'Direcciones')" :footer="t('Apps use the fastest one that answers: at home, the one at home.', 'Las apps usan la más rápida que responda: en casa, la de casa.')">
        <ListRow
          v-for="a in overview.addresses"
          :key="a.url"
          :href="a.url"
          :icon="KINDS[a.kind].icon"
          :tint="KINDS[a.kind].tint"
          :title="a.url.replace('https://', '')"
          :subtitle="KINDS[a.kind].label + (a.url.includes(here) ? t(' · you\'re here', ' · estás aquí') : '')"
          :chevron="false"
        />
        <ListRow to="/server/settings" icon="pencil" tint="gray" :title="t('Change addresses and settings', 'Cambiar direcciones y ajustes')" />
      </ListSection>

      <ListSection v-if="overview?.local_ca" :header="t('Certificate at home', 'Certificado de casa')" :footer="overview.local_ca.limited ? t('Only valid for names at home: trusting it on a device can\'t affect any other website. Devices trust it once from the page at http://' + overview.local_host + '.', 'Solo vale para nombres de casa: confiar en él en un dispositivo no afecta a ninguna otra web. Los dispositivos confían en él una vez desde la página de http://' + overview.local_host + '.') : t('This server\'s certificate at home was made before it could be limited to local names: a device that trusts it would accept it for any website. Limit it before trusting it on your devices.', 'El certificado de casa de este servidor se creó antes de poder limitarlo a nombres locales: un dispositivo que confíe en él lo aceptaría para cualquier web. Limítalo antes de confiar en él en tus dispositivos.')">
        <ListRow :title="t('Limited to your network', 'Limitado a tu red')" :value="overview.local_ca.limited ? t('Yes', 'Sí') : t('No', 'No')" />
        <ListRow :title="overview.local_ca.limited ? t('Renew it', 'Renovarlo') : t('Limit it to your network', 'Limitarlo a tu red')" clickable accent @click="renewCa" />
      </ListSection>

      <ListSection :header="t('Updates', 'Actualizaciones')" :footer="updateStatus">
        <ListRow :title="t('Version', 'Versión')" :value="host.version" />
        <ListRow v-if="host.latest && host.latest !== host.version" :title="t('Newest', 'Más reciente')" :value="host.latest" />
        <template v-if="updating">
          <ListRow :title="STEPS[host.update.state]"><template #trailing><Spinner :size="16" /></template></ListRow>
        </template>
        <ListRow v-else-if="host.available && host.can_update" :title="t(`Update to ${host.latest}`, `Actualizar a ${host.latest}`)" clickable accent :disabled="busy" @click="update" />
        <ListRow v-else :title="t('Look for updates', 'Buscar actualizaciones')" clickable accent :disabled="busy" @click="check">
          <template #trailing><Spinner v-if="busy" :size="16" /></template>
        </ListRow>
      </ListSection>

      <ListSection v-if="overview" :header="t('Storage', 'Almacenamiento')" :footer="overview.files.pool ? overview.files.pool.line : overview.files.path">
        <ListRow wrap-value :title="t('Files', 'Archivos')" :value="space ? t(`${size(space.free)} free of ${size(space.total)}`, `${size(space.free)} libres de ${size(space.total)}`) : overview.files.path" />
        <div v-if="space" class="meter-row">
          <div class="meter"><span :style="{ width: `${Math.round(usedPart * 100)}%` }" :class="{ full: usedPart > 0.9 }" /></div>
        </div>
      </ListSection>

      <ListSection v-if="overview" :header="t('Backups', 'Copias de seguridad')" :footer="overview.backup.dir ? t(`TPCloud's own data (accounts, settings, the photo index) goes to ${overview.backup.dir} every night. People's files aren't in it: they have their own disk.`, `Los datos de TPCloud (cuentas, ajustes, el índice de fotos) se copian cada noche en ${overview.backup.dir}. Los archivos de la gente no van ahí: tienen su propio disco.`) : t('Choose a folder in the settings to have them every night.', 'Elige una carpeta en los ajustes para tenerlas cada noche.')">
        <ListRow wrap-value :title="t('Nightly copy', 'Copia cada noche')" :value="backupLine" />
        <ListRow v-if="overview.backup.dir" :title="t('Back up now', 'Hacer una copia ahora')" clickable accent :disabled="overview.backup.running" @click="backupNow" />
      </ListSection>

      <ListSection v-if="overview" :header="t('Running', 'En marcha')">
        <ListRow v-for="p in overview.processes" :key="p.name" :title="p.name" :subtitle="p.running ? t(`since ${uptime(p.since)}`, `desde ${uptime(p.since)}`) + (p.restarts ? t(` · restarted ${p.restarts}×`, ` · reiniciado ${p.restarts}×`) : '') : (p.last_exit || t('stopped', 'parado'))">
          <template #trailing><span class="dot small" :class="{ bad: !p.running }" /></template>
        </ListRow>
      </ListSection>

      <p v-if="!host.can_update" class="footnote secondary pad">{{ t('This server isn\'t run by the tpcloud command, so it\'s managed where it runs.', 'Este servidor no lo ejecuta el comando tpcloud, así que se gestiona donde corre.') }}</p>
    </template>
    <p v-if="error" class="footnote danger pad">{{ error }}</p>
  </Page>
</template>

<style scoped>
.center { display: flex; justify-content: center; padding: 40px 0; }
.pad { padding: 0 16px; }
.hero { display: flex; align-items: center; gap: 14px; padding: 4px 16px 20px; }
.hero h2 { margin: 0; }
.hero p { margin: 2px 0 0; }
.dot { width: 14px; height: 14px; border-radius: 50%; background: var(--green); flex: 0 0 auto; box-shadow: 0 0 0 4px color-mix(in srgb, var(--green) 22%, transparent); }
.dot.small { width: 9px; height: 9px; box-shadow: none; }
.dot.bad { background: var(--orange); box-shadow: 0 0 0 4px color-mix(in srgb, var(--orange) 22%, transparent); }
.dot.small.bad { box-shadow: none; }
.meter-row { padding: 2px 16px 14px; }
.meter { height: 8px; border-radius: 4px; background: var(--fill-2); overflow: hidden; }
.meter span { display: block; height: 100%; border-radius: 4px; background: var(--accent); }
.meter span.full { background: var(--orange); }
</style>
