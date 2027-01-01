<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '@ui/api.js'
import { t } from '@ui/i18n.js'
import { isOn, stateName } from '@ui/machines.js'

// How things are, in one line of plain words: the server, the computers and the space left.
const props = defineProps({ user: { type: Object, required: true } })
const server = ref(null)
const machines = ref([])
const disk = ref(null)
const has = m => props.user.modules?.includes(m)

async function into(target, path, pick = x => x) {
  try { target.value = pick(await api(path)) } catch { /* that bit isn't said */ }
}
function health(o) {
  const down = (o.processes || []).filter(p => !p.running)
  if (down.length) return { text: t(`The server has something stopped: ${down.map(p => p.name).join(', ')}`, `El servidor tiene algo parado: ${down.map(p => p.name).join(', ')}`), bad: true }
  if (o.backup?.last && !o.backup.last.ok) return { text: t('The last backup failed', 'La última copia de seguridad falló'), bad: true }
  return { text: t('The server is fine', 'El servidor va bien') }
}
function load() {
  if (document.hidden) return
  if (props.user.is_admin) into(server, '/auth/admin/host/overview', health)
  if (props.user.is_admin && has('machines')) into(machines, '/machines/api/machines', list => list.filter(m => !m.host))
  if (has('store')) into(disk, '/store/api/files/disk')
}
const size = bytes => (bytes >= 1e12 ? `${(bytes / 1e12).toFixed(1)} TB` : `${Math.round(bytes / 1e9)} GB`)

let timer = null
onMounted(() => { load(); timer = setInterval(load, 20000) })
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <footer v-if="server || machines.length || disk" class="pane">
    <a v-if="server" href="/accounts/server" class="server" :class="{ bad: server.bad }">{{ server.text }}</a>
    <a v-for="m in machines" :key="m.id" :href="`/machines/${encodeURIComponent(m.id)}`"><i :class="{ on: isOn(m) }" />{{ m.name }}: {{ stateName(m).toLowerCase() }}</a>
    <a v-if="disk" href="/store/">{{ t(`${size(disk.free)} free`, `Quedan ${size(disk.free)} libres`) }}</a>
  </footer>
</template>

<style scoped>
footer { display: flex; flex-direction: column; justify-content: center; gap: 7px; padding: 16px 20px; font-size: 15px; color: var(--label-2); }
a { overflow-wrap: anywhere; }
a:hover { color: var(--label); text-decoration: underline; text-underline-offset: 4px; }
.server { font-weight: 600; color: var(--label); }
.server.bad { color: var(--red); }
i { display: inline-block; width: 8px; height: 8px; margin-right: 8px; border-radius: 50%; background: var(--label-4); vertical-align: 1px; }
i.on { background: var(--green); }
@media (max-width: 1099px) { footer { flex-flow: row wrap; justify-content: flex-start; gap: 8px 26px; } }
</style>
