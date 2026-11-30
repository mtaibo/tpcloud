<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import ListSection from '@ui/ListSection.vue'
import ListRow from '@ui/ListRow.vue'
import Segmented from '@ui/Segmented.vue'
import Spinner from '@ui/Spinner.vue'
import Toggle from '@ui/Toggle.vue'
import { api } from '@ui/api.js'
import { ask } from '@ui/dialog.js'
import Page from '../components/Page.vue'
import { t } from '@ui/i18n.js'

// The host's settings, changed from the web: the same answers as the setup (the host checks and
// applies them with the same engine), then a review of what changes, then the progress, which
// carries on across the restart at the end. Where the files are isn't changed from here.

const original = ref(null)
const form = ref(null)
const facts = ref(null)
const problems = ref([])
const stage = ref('edit') // edit · review · applying · done · failed
const progress = ref(null)
const error = ref('')
const busy = ref(false)
let timer = null

const otherNames = computed({
  get: () => (form.value?.local_names || []).join(', '),
  set: v => { form.value.local_names = v.split(/[\s,]+/).map(s => s.trim()).filter(Boolean) },
})

async function load() {
  try {
    const s = await api('/auth/admin/host/settings')
    original.value = JSON.parse(JSON.stringify(s.answers))
    form.value = s.answers
    facts.value = s.facts
  } catch (e) {
    error.value = e.message
  }
}

const problemOf = field => problems.value.find(p => p.field === field)?.message || ''

// What changes, in words, for the review.
const changes = computed(() => {
  const a = original.value
  const b = form.value
  if (!a || !b) return []
  const out = []
  const onOff = v => (v ? t('on', 'sí') : t('off', 'no'))
  const domain = d => (d.kind === 'none' ? t('none', 'ninguno') : `${d.hostname} (${d.kind === 'cloudflare' ? 'Cloudflare' : t('open port', 'puerto abierto')})`)
  if (a.name !== b.name) out.push([t('Name', 'Nombre'), a.name, b.name])
  if (a.local !== b.local) out.push([t('Answer at home', 'Responder en casa'), onOff(a.local), onOff(b.local)])
  if (b.local && a.local_host !== b.local_host) out.push([t('Name at home', 'Nombre en casa'), `${a.local_host}.local`, `${b.local_host}.local`])
  if (a.local_names.join() !== b.local_names.join()) out.push([t('Other names at home', 'Otros nombres en casa'), a.local_names.join(', ') || '—', b.local_names.join(', ') || '—'])
  if (a.tailscale !== b.tailscale) out.push(['Tailscale', onOff(a.tailscale), onOff(b.tailscale)])
  if (JSON.stringify(a.domain) !== JSON.stringify(b.domain)) out.push([t('Your domain', 'Tu dominio'), domain(a.domain), domain(b.domain)])
  if (a.store !== b.store) out.push([t('Files and photos', 'Archivos y fotos'), onOff(a.store), onOff(b.store)])
  if (a.home !== b.home) out.push([t('Home', 'Casa'), onOff(a.home), onOff(b.home)])
  if (a.backup_dir !== b.backup_dir) out.push([t('Backups folder', 'Carpeta de copias'), a.backup_dir || t('off', 'desactivadas'), b.backup_dir || t('off', 'desactivadas')])
  return out
})

const renamed = computed(() => original.value && form.value && form.value.local && original.value.local && original.value.local_host !== form.value.local_host)

async function review() {
  busy.value = true
  error.value = ''
  try {
    const r = await api('/auth/admin/host/settings/check', { method: 'POST', body: form.value })
    problems.value = r.problems || []
    if (!problems.value.length) stage.value = 'review'
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function apply(overwriteDns = false) {
  busy.value = true
  error.value = ''
  try {
    const r = await api('/auth/admin/host/settings/apply', { method: 'POST', body: { ...form.value, overwrite_dns: overwriteDns } })
    if (r.problems?.length) {
      problems.value = r.problems
      stage.value = 'edit'
      return
    }
    stage.value = 'applying'
    progress.value = { state: 'running', log: [] }
    poll()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function poll() {
  clearTimeout(timer)
  try {
    const p = await api('/auth/admin/host/settings/progress', { signedOut: 'throw' })
    progress.value = p
    if (p.state === 'done') {
      stage.value = 'done'
      return
    }
    if (p.state === 'failed') {
      stage.value = 'failed'
      if (p.dns_taken) {
        const ok = await ask({
          title: t(`${p.dns_taken} already points somewhere else`, `${p.dns_taken} ya apunta a otro sitio`),
          message: t('Replace that DNS record so it points to this server?', '¿Cambiar ese registro DNS para que apunte a este servidor?'),
          actions: [
            { label: t('Cancel', 'Cancelar'), role: 'cancel', value: false },
            { label: t('Replace', 'Cambiar'), value: true },
          ],
        })
        if (ok) apply(true)
      }
      return
    }
  } catch {
    // Restarting: it doesn't answer for a few seconds. Keep asking.
  }
  timer = setTimeout(poll, 1500)
}

// After a change of addresses, the page may be on one the host no longer answers on.
const newHome = computed(() => {
  const p = progress.value
  if (!p?.url) return ''
  const all = [p.url, ...(p.others || [])]
  return all.some(u => u.includes(window.location.host)) ? '' : p.url
})

onMounted(load)
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <Page :title="t('Server settings', 'Ajustes del servidor')">
    <div v-if="!form && !error" class="center"><Spinner :size="26" /></div>

    <template v-else-if="form && stage === 'edit'">
      <ListSection :footer="problemOf('name') || t('How the network is called in the apps.', 'Cómo se llama la red en las apps.')">
        <ListRow>
          <span class="row-title label">{{ t('Name', 'Nombre') }}</span>
          <template #trailing><input v-model="form.name" class="row-input trailing" :aria-label="t('Name', 'Nombre')" /></template>
        </ListRow>
      </ListSection>

      <ListSection :header="t('At home', 'En casa')" :footer="problemOf('local_host') || problemOf('local_names') || t('Devices on your network reach the server at this name, straight, without going through the internet. Other names: ones you set in your router.', 'Los dispositivos de tu red llegan al servidor con este nombre, directos, sin pasar por internet. Otros nombres: los que pongas en tu router.')">
        <ListRow :title="t('Answer at home', 'Responder en casa')">
          <template #trailing><Toggle v-model="form.local" :label="t('Answer at home', 'Responder en casa')" /></template>
        </ListRow>
        <template v-if="form.local">
          <ListRow>
            <span class="row-title label">{{ t('Name', 'Nombre') }}</span>
            <template #trailing>
              <span class="suffixed"><input v-model="form.local_host" class="row-input trailing" spellcheck="false" autocapitalize="off" :aria-label="t('Name at home', 'Nombre en casa')" /><span class="secondary">.local</span></span>
            </template>
          </ListRow>
          <ListRow>
            <span class="row-title label">{{ t('Other names', 'Otros nombres') }}</span>
            <template #trailing><input v-model.lazy="otherNames" class="row-input trailing" spellcheck="false" autocapitalize="off" placeholder="nube.casa" :aria-label="t('Other names', 'Otros nombres')" /></template>
          </ListRow>
        </template>
      </ListSection>

      <ListSection :header="t('From outside', 'Desde fuera')" :footer="problemOf('domain') || problemOf('reach') || (form.domain.kind === 'cloudflare' ? t('Through a Cloudflare Tunnel: nothing to open in your router.', 'Por un túnel de Cloudflare: nada que abrir en tu router.') : form.domain.kind === 'open_port' ? t('Port 443 of your router must reach this server.', 'El puerto 443 de tu router debe llegar a este servidor.') : '')">
        <ListRow v-if="facts.tailscale || form.tailscale" :title="'Tailscale'" :subtitle="facts.tailscale || ''">
          <template #trailing><Toggle v-model="form.tailscale" label="Tailscale" /></template>
        </ListRow>
        <div class="seg-row">
          <Segmented v-model="form.domain.kind" :options="[{ value: 'none', label: t('No domain', 'Sin dominio') }, { value: 'cloudflare', label: 'Cloudflare' }, { value: 'open_port', label: t('Open port', 'Puerto abierto') }]" />
        </div>
        <ListRow v-if="form.domain.kind !== 'none'">
          <span class="row-title label">{{ t('Address', 'Dirección') }}</span>
          <template #trailing><input v-model="form.domain.hostname" class="row-input trailing" spellcheck="false" autocapitalize="off" placeholder="cloud.example.com" :aria-label="t('Address', 'Dirección')" /></template>
        </ListRow>
        <ListRow v-if="form.domain.kind === 'cloudflare' && facts.has_token" :title="t('Use the tunnel you have', 'Usar el túnel que tienes')">
          <template #trailing><Toggle :model-value="!form.domain.new" :label="t('Use the tunnel you have', 'Usar el túnel que tienes')" @update:model-value="v => (form.domain.new = !v)" /></template>
        </ListRow>
      </ListSection>

      <ListSection :header="t('Modules', 'Módulos')">
        <ListRow :title="t('Files and photos', 'Archivos y fotos')"><template #trailing><Toggle v-model="form.store" :label="t('Files and photos', 'Archivos y fotos')" /></template></ListRow>
        <ListRow :title="t('Home', 'Casa')" :subtitle="t('Blinds and switches', 'Persianas e interruptores')"><template #trailing><Toggle v-model="form.home" :label="t('Home', 'Casa')" /></template></ListRow>
      </ListSection>

      <ListSection :header="t('Backups', 'Copias de seguridad')" :footer="problemOf('backup_dir') || t('A folder for the nightly copy of TPCloud\'s own data, ideally on another disk. Empty: no copies.', 'Una carpeta para la copia de cada noche de los datos de TPCloud, mejor en otro disco. Vacía: sin copias.')">
        <ListRow>
          <span class="row-title label">{{ t('Folder', 'Carpeta') }}</span>
          <template #trailing><input v-model="form.backup_dir" class="row-input trailing" spellcheck="false" placeholder="/mnt/backup" :aria-label="t('Folder', 'Carpeta')" /></template>
        </ListRow>
      </ListSection>

      <ListSection :footer="changes.length ? '' : t('Nothing changed yet.', 'Todavía no has cambiado nada.')">
        <ListRow :title="t('Review changes', 'Revisar cambios')" clickable accent centered :disabled="busy || !changes.length" @click="review">
          <template #trailing><Spinner v-if="busy" :size="16" /></template>
        </ListRow>
      </ListSection>
    </template>

    <template v-else-if="form && stage === 'review'">
      <ListSection :header="t('What changes', 'Qué cambia')" :footer="renamed ? t(`${original.local_host}.local keeps working too, so nothing that saved it breaks. You can remove it from the other names later.`, `${original.local_host}.local también sigue funcionando, así que nada que lo tuviera guardado se rompe. Puedes quitarlo de los otros nombres más adelante.`) : ''">
        <ListRow v-for="c in changes" :key="c[0]" :title="c[0]" :subtitle="`${c[1]} → ${c[2]}`" />
      </ListSection>
      <ListSection :footer="t('The server restarts with the new settings: a few seconds without service. Nothing is lost.', 'El servidor se reinicia con los ajustes nuevos: unos segundos sin servicio. No se pierde nada.')">
        <ListRow :title="t('Apply', 'Aplicar')" clickable accent centered :disabled="busy" @click="apply()">
          <template #trailing><Spinner v-if="busy" :size="16" /></template>
        </ListRow>
        <ListRow :title="t('Back', 'Volver')" clickable centered @click="stage = 'edit'" />
      </ListSection>
    </template>

    <template v-else-if="stage === 'applying' || stage === 'done' || stage === 'failed'">
      <ListSection :header="stage === 'done' ? t('Done', 'Hecho') : stage === 'failed' ? t('It didn\'t work', 'No ha funcionado') : t('Applying', 'Aplicando')">
        <ListRow v-for="(line, i) in progress?.log || []" :key="i" :title="line[1]">
          <template #trailing><span v-if="line[0] === 'done'" class="ok">✓</span></template>
        </ListRow>
        <ListRow v-if="progress?.sign_in" :title="t('Sign in to Cloudflare', 'Inicia sesión en Cloudflare')" :subtitle="t('Open it on any device and pick your domain', 'Ábrelo en cualquier dispositivo y elige tu dominio')" :href="progress.sign_in" />
        <ListRow v-if="stage === 'applying'" :title="progress?.state === 'restarting' ? t('Restarting with the new settings…', 'Reiniciando con los ajustes nuevos…') : t('Working…', 'Trabajando…')">
          <template #trailing><Spinner :size="16" /></template>
        </ListRow>
      </ListSection>
      <p v-if="stage === 'failed'" class="footnote danger pad">{{ progress?.error }}</p>
      <ListSection v-if="stage === 'done'">
        <ListRow v-if="newHome" :title="t(`Open it at ${newHome.replace('https://', '')}`, `Abrirlo en ${newHome.replace('https://', '')}`)" :href="newHome" accent />
        <ListRow to="/server" :title="t('Back to the server', 'Volver al servidor')" />
      </ListSection>
      <ListSection v-if="stage === 'failed'">
        <ListRow :title="t('Back to the settings', 'Volver a los ajustes')" clickable accent centered @click="stage = 'edit'" />
      </ListSection>
    </template>

    <p v-if="error" class="footnote danger pad">{{ error }}</p>
  </Page>
</template>

<style scoped>
.center { display: flex; justify-content: center; padding: 40px 0; }
.pad { padding: 0 16px; }
.label { flex: 0 0 auto; width: auto; white-space: nowrap; margin-right: 12px; }
.suffixed { display: flex; align-items: baseline; gap: 1px; min-width: 0; flex: 1 1 auto; justify-content: flex-end; }
.suffixed input { min-width: 0; width: 100%; }
.seg-row { padding: 10px 16px; }
.ok { color: var(--green); font-weight: 600; }
</style>
