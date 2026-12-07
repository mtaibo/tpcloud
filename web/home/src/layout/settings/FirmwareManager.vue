<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { Check, Circle, CircleCheck, HardDriveDownload, MoreHorizontal, RefreshCw, Trash2 } from 'lucide-vue-next'

import ListSection from '@ui/ListSection.vue'
import ListRow     from '@ui/ListRow.vue'
import Segmented   from '@ui/Segmented.vue'
import Spinner     from '@ui/Spinner.vue'
import Toggle      from '@ui/Toggle.vue'

import { api } from '@/config/api'
import { onEvent } from '@/config/socket'
import { ask, toast } from '@ui/dialog.js'
import { openMenu } from '@/menu.js'
import { locale, t as tr } from '@ui/i18n.js'

// The binaries the switches update from: upload a new one, mark which is active, delete old ones.
const firmwares = ref([])
const uploading = ref(false)
const fileInput = ref(null)
const selectedFile = ref(null)
const form = ref({ name: '', chip: '', target: 'blinds', version: '', features: '', notes: '' })

const targets = computed(() => [
    { value: 'blinds', label: tr('Blinds', 'Persianas') },
    { value: 'lights', label: tr('Lights', 'Luces') },
])
const targetName = t => targets.value.find(x => x.value === t)?.label ?? t
const canUpload = computed(() => selectedFile.value && form.value.name && form.value.chip && form.value.version && !uploading.value)

onMounted(load)
onMounted(loadRollout)
onUnmounted(onEvent('ota_progress', data => { if (data) { rollout.value = data; plan.value = null } }))

// Bulk OTA: preview which switches would update (dry run), untick any, then send it to the rest.
// The API goes a few at a time and waits for each one to come back on the new version.
const otaForm  = ref({ target: 'lights', force: false, offline: false })
const plan     = ref(null)         // dry-run devices, before starting
const excluded = ref(new Set())    // ids unticked in the plan
const rollout  = ref(null)         // the running or last rollout, from the API
const otaBusy  = ref(false)

const otaTargets = computed(() => [
    { value: 'lights', label: tr('Lights', 'Luces') },
    { value: 'blinds', label: tr('Blinds', 'Persianas') },
    { value: 'all',    label: tr('All', 'Todo') },
])
const running  = computed(() => ['running', 'cancelling'].includes(rollout.value?.state))
const selected = computed(() => (plan.value ?? []).filter(d => d.status === 'queued' && !excluded.value.has(d.id)))
const otaRows  = computed(() => plan.value ?? rollout.value?.devices ?? [])
const otaDone  = computed(() => {
    const list = rollout.value?.devices ?? []
    const n = s => list.filter(d => d.status === s).length
    return { updated: n('updated'), failed: n('failed'), active: n('updating') + n('queued'), total: list.filter(d => d.status !== 'skipped').length }
})

const STATUS = {
    queued:    { en: 'Queued',    es: 'En cola',       badge: '' },
    updating:  { en: 'Updating',  es: 'Actualizando',  badge: 'blue' },
    updated:   { en: 'Updated',   es: 'Actualizado',   badge: 'green' },
    failed:    { en: 'Failed',    es: 'Falló',         badge: 'red' },
    skipped:   { en: 'Skipped',   es: 'Omitido',       badge: '' },
    cancelled: { en: 'Cancelled', es: 'Cancelado',     badge: 'orange' },
}
const DETAILS = {
    'offline': 'desconectado',
    'already up to date': 'ya está al día',
    'no active lights firmware': 'no hay firmware de luces activo',
    'no active blinds firmware': 'no hay firmware de persianas activo',
    "locked, that firmware can't keep the lock": 'bloqueado, ese firmware no mantiene el bloqueo',
    'OTA already sent, check its version later': 'OTA ya enviada, revisa su versión más tarde',
}
const statusLabel = d => tr(STATUS[d.status]?.en ?? d.status, STATUS[d.status]?.es ?? d.status)
const detailText = d => d.detail ? tr(d.detail, DETAILS[d.detail] ?? d.detail) : ''
const otaSubtitle = d => [d.name, `${d.from ?? '?'} → ${d.to ?? '?'}`, detailText(d)].filter(Boolean).join(' · ')
const errorDetail = e => e?.response?.data?.detail

async function loadRollout() {
    try {
        const job = await api.getBulkOTA()
        rollout.value = job.state === 'idle' ? null : job
    } catch (e) { console.error('TPHome - Error loading OTA rollout:', e) }
}

async function preview() {
    otaBusy.value = true
    try {
        const res = await api.startBulkOTA({
            target: otaForm.value.target, force: otaForm.value.force,
            include_offline: otaForm.value.offline, dry_run: true,
        })
        plan.value = res.devices
        excluded.value = new Set()
        if (!running.value) rollout.value = null
    } catch (e) {
        console.error('TPHome - OTA preview error:', e)
        toast(errorDetail(e) ?? tr('Couldn’t check the devices', 'No se pudieron revisar los dispositivos'), 'warning')
    } finally {
        otaBusy.value = false
    }
}

function toggleDevice(d) {
    if (d.status !== 'queued') return
    const next = new Set(excluded.value)
    next.has(d.id) ? next.delete(d.id) : next.add(d.id)
    excluded.value = next
}

async function startRollout() {
    const ids = selected.value.map(d => d.id)
    if (!ids.length) return
    const ok = await ask({
        title: tr(`Update ${ids.length} device${ids.length === 1 ? '' : 's'}?`, `¿Actualizar ${ids.length} dispositivo${ids.length === 1 ? '' : 's'}?`),
        message: tr('Each one downloads the active firmware and restarts. It goes a few at a time and takes about a minute per switch.', 'Cada uno descarga el firmware activo y se reinicia. Van de pocos en pocos y tarda alrededor de un minuto por interruptor.'),
        actions: [
            { label: tr('Cancel', 'Cancelar'), role: 'cancel', value: false },
            { label: tr('Update', 'Actualizar'), value: true },
        ],
    })
    if (!ok) return
    otaBusy.value = true
    try {
        const res = await api.startBulkOTA({ ids, force: otaForm.value.force, include_offline: otaForm.value.offline })
        if (res.state === 'nothing_to_do') {
            toast(tr('Nothing to update', 'No hay nada que actualizar'))
            plan.value = res.devices
            return
        }
        rollout.value = res
        plan.value = null
    } catch (e) {
        console.error('TPHome - OTA start error:', e)
        toast(errorDetail(e) ?? tr('Couldn’t start the update', 'No se pudo empezar la actualización'), 'warning')
    } finally {
        otaBusy.value = false
    }
}

async function cancelRollout() {
    try { rollout.value = await api.cancelBulkOTA() }
    catch (e) { console.error('TPHome - OTA cancel error:', e); toast(errorDetail(e) ?? tr('Couldn’t cancel', 'No se pudo cancelar'), 'warning') }
}

function clearOta() { plan.value = null; if (!running.value) rollout.value = null }

async function load() {
    try { firmwares.value = await api.getFirmwares() }
    catch (e) { console.error('TPHome - Error loading firmwares:', e) }
}

function onFile(e) {
    const file = e.target.files[0]
    // .bin for the ESP8266 blinds, .uf2 for the BK7231N lights (their OTA only takes UF2)
    selectedFile.value = file && /\.(bin|uf2)$/.test(file.name) ? file : null
    if (file && !selectedFile.value) {
        toast(tr('It has to be a .bin or .uf2 file', 'Tiene que ser un archivo .bin o .uf2'), 'warning')
    } else if (selectedFile.value) {
        const isUf2 = /\.uf2$/i.test(file.name)
        form.value.target = isUf2 ? 'lights' : 'blinds'
        if (!form.value.chip) form.value.chip = isUf2 ? 'BK7231N' : 'ESP8266'
        if (!form.value.name) form.value.name = isUf2 ? tr('Lights', 'Luces') : tr('Blinds', 'Persianas')
        const verMatch = file.name.match(/(\d+\.\d+\.\d+)/)
        if (!form.value.version && verMatch) form.value.version = verMatch[1]
    }
    e.target.value = ''
}

async function upload() {
    if (!canUpload.value) return
    uploading.value = true
    try {
        await api.uploadFirmware(selectedFile.value, { ...form.value })
        form.value = { name: '', chip: '', target: 'blinds', version: '', features: '', notes: '' }
        selectedFile.value = null
        toast(tr('Firmware uploaded', 'Firmware subido'))
        await load()
    } catch (e) {
        console.error('TPHome - Upload error:', e)
        toast(tr('Couldn’t upload', 'No se pudo subir'), 'warning')
    } finally {
        uploading.value = false
    }
}

async function activate(fw) {
    try { await api.activateFirmware(fw.id); toast(tr(`v${fw.version} is now the active one`, `v${fw.version} es ahora la activa`)); await load() }
    catch (e) { console.error('TPHome - Activate error:', e); toast(tr('Couldn’t activate', 'No se pudo activar'), 'warning') }
}

async function remove(fw) {
    const ok = await ask({
        title: tr(`Delete ${fw.name} v${fw.version}?`, `¿Eliminar ${fw.name} v${fw.version}?`),
        message: tr('The switches won’t be able to install this version any more.', 'Los interruptores ya no podrán instalar esta versión.'),
        actions: [
            { label: tr('Cancel', 'Cancelar'), role: 'cancel', value: false },
            { label: tr('Delete', 'Eliminar'), role: 'destructive', value: true },
        ],
    })
    if (!ok) return
    try { await api.deleteFirmware(fw.id); await load() }
    catch (e) { console.error('TPHome - Delete error:', e); toast(tr('Couldn’t delete', 'No se pudo eliminar'), 'warning') }
}

function menu(e, fw) {
    openMenu(e.currentTarget, [
        !fw.active && { label: tr('Mark as active', 'Marcar como activa'), icon: Check, action: () => activate(fw) },
        { label: tr('Delete', 'Eliminar'), icon: Trash2, danger: true, action: () => remove(fw) },
    ])
}

const when = d => new Date(d).toLocaleDateString(locale(), { day: 'numeric', month: 'short', year: 'numeric' })
</script>

<template>
    <div class="view">
        <div class="page">
            <header class="page-header">
                <h1 class="large-title">Firmware</h1>
            </header>

            <div class="columns">
                <section>
                    <ListSection :header="tr('Upload firmware', 'Subir firmware')">
                        <ListRow :title="tr('File', 'Archivo')" clickable @click="fileInput.click()">
                            <template #trailing>
                                <span class="row-value file">{{ selectedFile ? selectedFile.name : tr('Choose .bin or .uf2…', 'Elegir .bin o .uf2…') }}</span>
                            </template>
                        </ListRow>
                        <ListRow :title="tr('Name', 'Nombre')">
                            <template #trailing><input v-model="form.name" class="row-input trailing" :placeholder="tr('Blind', 'Persiana')" /></template>
                        </ListRow>
                        <ListRow :title="tr('Version', 'Versión')">
                            <template #trailing><input v-model="form.version" class="row-input trailing" placeholder="2.2.0" /></template>
                        </ListRow>
                        <ListRow title="Chip">
                            <template #trailing><input v-model="form.chip" class="row-input trailing" placeholder="ESP8266" /></template>
                        </ListRow>
                        <div class="row target">
                            <Segmented v-model="form.target" :options="targets" />
                        </div>
                        <ListRow :title="tr('Features', 'Características')">
                            <template #trailing><input v-model="form.features" class="row-input trailing" :placeholder="tr('1G/2G, BLE, OTA…', '1G/2G, BLE, OTA…')" /></template>
                        </ListRow>
                        <div class="row notes">
                            <textarea v-model="form.notes" class="row-input" rows="2" :placeholder="tr('Notes or changes', 'Notas o cambios')" />
                        </div>
                    </ListSection>
                    <input ref="fileInput" type="file" accept=".bin,.uf2" hidden @change="onFile" />
                    <button class="btn btn-prominent block upload" type="button" :disabled="!canUpload" @click="upload">
                        <Spinner v-if="uploading" :size="18" style="color: #fff" />
                        <span v-else>{{ tr('Upload', 'Subir') }}</span>
                    </button>
                </section>

                <section>
                    <ListSection
                        :header="tr('Update devices', 'Actualizar dispositivos')"
                        :footer="tr('Installs the active firmware over the air, a few switches at a time. Check first, untick any you want to leave out, then update.', 'Instala el firmware activo por OTA, de pocos en pocos. Revisa primero, desmarca los que quieras dejar fuera y actualiza.')"
                    >
                        <div class="row target">
                            <Segmented v-model="otaForm.target" :options="otaTargets" />
                        </div>
                        <ListRow :title="tr('Include up-to-date ones', 'Incluir los que ya están al día')">
                            <template #trailing><Toggle v-model="otaForm.force" :label="tr('Include up-to-date ones', 'Incluir los que ya están al día')" /></template>
                        </ListRow>
                        <ListRow :title="tr('Include offline ones', 'Incluir los desconectados')">
                            <template #trailing><Toggle v-model="otaForm.offline" :label="tr('Include offline ones', 'Incluir los desconectados')" /></template>
                        </ListRow>
                    </ListSection>
                    <button v-if="!running && !plan" class="btn btn-bordered block upload" type="button" :disabled="otaBusy" @click="preview">
                        <Spinner v-if="otaBusy" :size="18" />
                        <span v-else>{{ tr('Check devices', 'Revisar dispositivos') }}</span>
                    </button>

                    <template v-if="otaRows.length">
                        <ListSection :header="plan ? tr('To update', 'Para actualizar') : running ? tr(`Updating · ${otaDone.updated + otaDone.failed} of ${otaDone.total}`, `Actualizando · ${otaDone.updated + otaDone.failed} de ${otaDone.total}`) : tr(`Last update · ${otaDone.updated} updated, ${otaDone.failed} failed`, `Última actualización · ${otaDone.updated} actualizados, ${otaDone.failed} fallidos`)">
                            <ListRow
                                v-for="d in otaRows"
                                :key="d.id"
                                small-subtitle
                                :clickable="!!plan && d.status === 'queued'"
                                :class="{ dimmed: d.status === 'skipped' || (plan && excluded.has(d.id)) }"
                                @click="plan && toggleDevice(d)"
                            >
                                <template #leading>
                                    <span v-if="plan" class="pick" :class="{ on: d.status === 'queued' && !excluded.has(d.id) }">
                                        <CircleCheck v-if="d.status === 'queued' && !excluded.has(d.id)" :size="22" :stroke-width="2" />
                                        <Circle v-else :size="22" :stroke-width="1.6" />
                                    </span>
                                    <span v-else class="row-icon" :style="{ background: d.status === 'updated' ? 'var(--green)' : d.status === 'failed' ? 'var(--red)' : d.status === 'updating' ? 'var(--accent)' : 'var(--gray)' }">
                                        <RefreshCw :size="16" :stroke-width="2" :class="{ spin: d.status === 'updating' }" />
                                    </span>
                                </template>
                                <span class="row-title">{{ d.id }}</span>
                                <span class="row-subtitle small">{{ otaSubtitle(d) }}</span>
                                <template #trailing>
                                    <span v-if="!plan || d.status !== 'queued'" class="badge" :class="STATUS[d.status]?.badge">{{ statusLabel(d) }}</span>
                                </template>
                            </ListRow>
                        </ListSection>
                        <div class="ota-actions">
                            <template v-if="plan">
                                <button class="btn btn-bordered" type="button" @click="clearOta">{{ tr('Cancel', 'Cancelar') }}</button>
                                <button class="btn btn-prominent" type="button" :disabled="!selected.length || otaBusy || running" @click="startRollout">
                                    <Spinner v-if="otaBusy" :size="18" style="color: #fff" />
                                    <span v-else>{{ selected.length ? tr(`Update ${selected.length}`, `Actualizar ${selected.length}`) : tr('Nothing to update', 'Nada que actualizar') }}</span>
                                </button>
                            </template>
                            <button v-else-if="running" class="btn btn-bordered destructive" type="button" :disabled="rollout.state === 'cancelling'" @click="cancelRollout">
                                {{ rollout.state === 'cancelling' ? tr('Stopping…', 'Deteniendo…') : tr('Stop the update', 'Detener la actualización') }}
                            </button>
                            <button v-else class="btn btn-bordered" type="button" @click="clearOta">{{ tr('Done', 'Listo') }}</button>
                        </div>
                    </template>

                    <ListSection v-if="firmwares.length" :header="tr('Versions', 'Versiones')" :footer="tr('The active one is what a device installs. Lights and blinds each have their own.', 'La activa es la que instala un dispositivo. Luces y persianas tienen cada una la suya.')">
                        <ListRow
                            v-for="fw in firmwares"
                            :key="fw.id"
                            small-subtitle
                        >
                            <template #leading>
                                <span class="row-icon" :style="{ background: fw.active ? 'var(--green)' : 'var(--gray)' }"><HardDriveDownload :size="17" :stroke-width="2" /></span>
                            </template>
                            <span class="row-title">{{ fw.name }} v{{ fw.version }}</span>
                            <span class="row-subtitle small">{{ [fw.chip, targetName(fw.target), when(fw.uploaded_at), fw.notes].filter(Boolean).join(' · ') }}</span>
                            <span v-if="fw.features?.length" class="fw-features">
                                <span v-for="feat in fw.features" :key="feat" class="badge">{{ feat }}</span>
                            </span>
                            <template #trailing>
                                <span v-if="fw.active" class="badge green">{{ tr('Active', 'Activa') }}</span>
                                <button class="more" type="button" :aria-label="tr('More', 'Más')" @click="menu($event, fw)"><MoreHorizontal :size="18" :stroke-width="2.2" /></button>
                            </template>
                        </ListRow>
                    </ListSection>
                    <div v-else class="empty">
                        <HardDriveDownload :size="44" :stroke-width="1.5" class="empty-icon" />
                        <h3>{{ tr('No firmware', 'Sin firmwares') }}</h3>
                        <p class="subheadline">{{ tr('Upload a .bin (blinds) or .uf2 (lights) to be able to update the switches.', 'Sube un .bin (persianas) o .uf2 (luces) para poder actualizar los interruptores.') }}</p>
                    </div>
                </section>
            </div>
        </div>
    </div>
</template>

<style scoped>
.columns { display: grid; gap: 0 24px; }
@media (min-width: 1100px) { .columns { grid-template-columns: 1fr 1fr; align-items: start; } }
.file { max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--accent); }
.row-input.trailing { width: 150px; }
.target { padding-top: 10px; padding-bottom: 10px; }
.target .segmented { width: 100%; }
.notes textarea { resize: none; font-size: 17px; padding: 6px 0; }
.upload { margin: -12px 0 26px; }
.fw-features { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 5px; }
.more { width: 32px; height: 32px; display: grid; place-items: center; border-radius: 50%; color: var(--accent); background: var(--fill-3); }
.more:hover { background: var(--fill-2); }
.ota-actions { display: flex; gap: 10px; margin: -12px 0 26px; }
.ota-actions .btn { flex: 1; }
.pick { width: 30px; display: grid; place-items: center; color: var(--label-3); }
.pick.on { color: var(--accent); }
.dimmed { opacity: 0.55; }
.spin { animation: spin 1.1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
