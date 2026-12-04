<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { Blinds, ChevronLeft, Cpu, Lightbulb } from 'lucide-vue-next'

import ListSection from '@ui/ListSection.vue'
import ListRow     from '@ui/ListRow.vue'
import Toggle      from '@ui/Toggle.vue'
import Spinner     from '@ui/Spinner.vue'
import MapPopup    from './MapPopup.vue'
import DeviceLogs  from '@/components/DeviceLogs.vue'

import { useDevices } from '@/config/devices'
import { api } from '@/config/api'
import { pendingDeviceId } from '@/config/sections'
import { onEvent } from '@/config/socket'
import { useDeviceDetail } from '@/config/useDeviceDetail'
import { session } from '@/config/user'
import { t } from '@ui/i18n.js'

// Every switch: the new ones waiting to be placed, configured blinds and light switches (1G/2G),
// and each device's detail view (actions, bindings/preferences, pins, firmware and MQTT log).
const store = useDevices()
const isAdmin = computed(() => session.user?.is_admin === true)

// ---- List ----

const pendingDevices  = ref([])
const selectedPending = ref(null)

async function fetchPending() {
    try { pendingDevices.value = (await api.getPending()).map(mac => ({ mac })) }
    catch (e) { console.error('TPHome - Error fetching pending devices:', e) }
}
function onConfigDone() { selectedPending.value = null; fetchPending(); store.setup() }

onMounted(fetchPending)
onUnmounted(onEvent('device_pending', fetchPending))

const allMapLights = computed(() =>
    Object.entries(store.storage.lights ?? {}).map(([id, d]) => ({ id, name: d.name }))
)

function lightName(lightId) {
    if (!lightId) return ''
    return store.storage.lights?.[lightId]?.name ?? lightId
}

function switchSubtitle(sw) {
    const parts = [sw.id, `${sw.channels ?? 1}G`]
    const targets = (sw.bindings ?? [])
        .filter(b => b.role !== 0 && b.light_id)
        .map(b => {
            const label = b.name || lightName(b.light_id)
            return b.role === 2 ? `${label} (${t('sat', 'sat')})` : label
        })
    if (targets.length) parts.push(targets.join(', '))
    if (sw.locked) parts.push(t('Locked', 'Bloqueado'))
    return parts.join(' · ')
}

const groups = computed(() => [
    {
        label: t('Blinds', 'Persianas'),
        icon: Blinds,
        devices: Object.entries(store.storage.blinds ?? {}).map(([id, d]) => ({ id, ...d, category: 'blinds' })),
    },
    {
        label: t('Light switches', 'Interruptores de luz'),
        icon: Lightbulb,
        devices: Object.entries(store.storage.switches ?? {}).map(([id, d]) => ({ id, ...d, category: 'switches' })),
    },
].filter(g => g.devices.length))

// ---- Detail ----

const {
    selectedDevice, devicePrefs, deviceMap,
    firmwareList, selectedFirmware,
    savingPrefs, savingMap, flashingFirmware,
    switchName, switchChannels, savingSwitch, channelForms, savingChannel,
    showPins, savingPins, pinsForm,
    prefLabels, mapLabels, timeKeys, percentKeys,
    prefsChanged, mapChanged,
    open: openDevice, close: closeDevice,
    ping, getInfo, reboot, toggleLock, resetPosition, deleteDevice,
    savePrefs, saveMap, saveSwitchMeta, saveChannel, savePins, flashFirmware,
} = useDeviceDetail()

watch(pendingDeviceId, id => {
    if (!id) return
    if (store.storage.switches?.[id]) {
        openDevice({ ...store.storage.switches[id], id, category: 'switches' })
    } else if (store.storage.lights?.[id]?.master?.switch_id) {
        const swId = store.storage.lights[id].master.switch_id
        if (store.storage.switches?.[swId]) {
            openDevice({ ...store.storage.switches[swId], id: swId, category: 'switches' })
        }
    } else if (store.storage.blinds?.[id]) {
        openDevice({ ...store.storage.blinds[id], id, category: 'blinds' })
    }
    pendingDeviceId.value = null
}, { immediate: true })

const live = computed(() => {
    const d = selectedDevice.value
    return d ? store.storage[d.category]?.[d.id] ?? d : null
})
const locked = computed(() => !!live.value?.locked)
const isSwitch = computed(() => selectedDevice.value?.category === 'switches')

// Times and percentages are stored in hundredths; they're edited in seconds and percent.
const scaled = key => timeKeys.value.has(key) || percentKeys.value.has(key)
const unit = key => (timeKeys.value.has(key) ? 's' : percentKeys.value.has(key) ? '%' : '')
const shown = key => (scaled(key) ? (Number(devicePrefs[key]) / 100).toString() : devicePrefs[key])
function setPref(key, raw) {
    if (scaled(key)) devicePrefs[key] = Math.round(Number(String(raw).replace(',', '.')) * 100)
    else devicePrefs[key] = raw
}
</script>

<template>
    <div class="view">
        <Transition name="push" mode="out-in">
            <!-- One device -->
            <div v-if="selectedDevice" :key="selectedDevice.id" class="page">
                <div class="bar">
                    <button class="back" type="button" @click="closeDevice">
                        <ChevronLeft :size="22" :stroke-width="2.4" />{{ t('Devices', 'Dispositivos') }}
                    </button>
                </div>

                <header class="device-head">
                    <span class="device-icon">
                        <component :is="selectedDevice.category === 'blinds' ? Blinds : Lightbulb" :size="30" :stroke-width="1.8" />
                    </span>
                    <h1 class="title-1">{{ live.name }}</h1>
                    <div class="badges">
                        <span class="mono secondary">{{ selectedDevice.id }}</span>
                        <span v-if="isSwitch" class="badge blue">{{ live.channels ?? 1 }}G</span>
                        <span v-if="live.hardware?.firmware_version" class="mono secondary">v{{ live.hardware.firmware_version }}</span>
                        <span class="badge" :class="live.connection?.online ? 'green' : 'red'">{{ live.connection?.online ? t('Online', 'Conectado') : t('Offline', 'Sin conexión') }}</span>
                        <span v-if="locked" class="badge orange">{{ t('Locked', 'Bloqueado') }}</span>
                    </div>
                </header>

                <div class="columns">
                    <div>
                        <ListSection :header="t('Actions', 'Acciones')">
                            <ListRow icon="network" tint="green" title="Ping" clickable @click="ping()" />
                            <ListRow icon="refresh" tint="blue" :title="t('Refresh information', 'Actualizar información')" clickable @click="getInfo()" />
                            <ListRow
                                v-if="isAdmin"
                                icon="lock"
                                tint="orange"
                                :title="locked ? t('Unlock', 'Desbloquear') : t('Lock', 'Bloquear')"
                                clickable
                                @click="toggleLock()"
                            />
                            <ListRow v-if="selectedDevice.category === 'blinds'" icon="location" tint="indigo" :title="t('Reset position', 'Reiniciar posición')" clickable @click="resetPosition()" />
                            <ListRow v-if="isAdmin" icon="refresh" tint="gray" :title="t('Restart switch', 'Reiniciar interruptor')" clickable @click="reboot()" />
                            <ListRow v-if="!locked" :title="t('Delete device', 'Eliminar dispositivo')" clickable destructive @click="deleteDevice()" />
                        </ListSection>

                        <!-- Light Switch metadata (name, 1G/2G) -->
                        <template v-if="isSwitch && isAdmin">
                            <ListSection :header="t('Switch', 'Interruptor')">
                                <ListRow :title="t('Name', 'Nombre')">
                                    <template #trailing>
                                        <input v-model="switchName" class="row-input trailing wide" type="text" :placeholder="selectedDevice.id" />
                                    </template>
                                </ListRow>
                                <ListRow :title="t('Buttons', 'Botones')">
                                    <template #trailing>
                                        <select v-model.number="switchChannels" class="row-select">
                                            <option :value="1">{{ t('1 button (1G)', '1 botón (1G)') }}</option>
                                            <option :value="2">{{ t('2 buttons (2G)', '2 botones (2G)') }}</option>
                                        </select>
                                    </template>
                                </ListRow>
                            </ListSection>
                            <button class="btn btn-prominent block save" type="button" :disabled="savingSwitch" @click="saveSwitchMeta()">
                                <Spinner v-if="savingSwitch" :size="18" style="color: #fff" />
                                <span v-else>{{ t('Save switch', 'Guardar interruptor') }}</span>
                            </button>

                            <!-- Per-channel bindings (1G or 2G) -->
                            <template v-for="ch in channelForms" :key="ch.channel">
                                <ListSection :header="t(`Button ${ch.channel + 1}`, `Botón ${ch.channel + 1}`)">
                                    <ListRow :title="t('Button name', 'Nombre del botón')">
                                        <template #trailing>
                                            <input v-model="ch.name" class="row-input trailing wide" type="text" :placeholder="t('Optional', 'Opcional')" />
                                        </template>
                                    </ListRow>
                                    <ListRow :title="t('Target light', 'Luz controlada')">
                                        <template #trailing>
                                            <select v-model="ch.light_id" class="row-select">
                                                <option value="">{{ t('None', 'Ninguna') }}</option>
                                                <option v-for="l in allMapLights" :key="l.id" :value="l.id">
                                                    {{ l.name }} ({{ l.id }})
                                                </option>
                                            </select>
                                        </template>
                                    </ListRow>
                                    <ListRow :title="t('Role', 'Rol')">
                                        <template #trailing>
                                            <select v-model.number="ch.role" class="row-select">
                                                <option :value="1">{{ t('Master (controls lamp)', 'Maestro (lleva la carga)') }}</option>
                                                <option :value="2">{{ t('Satellite (multi-way)', 'Satélite (conmutada)') }}</option>
                                                <option :value="0">{{ t('Disabled', 'Desactivado') }}</option>
                                            </select>
                                        </template>
                                    </ListRow>
                                    <ListRow v-if="ch.role === 1" :title="t('Local relay', 'Relé físico')">
                                        <template #trailing>
                                            <select v-model.number="ch.relay_idx" class="row-select">
                                                <option :value="0">{{ t('Relay 1', 'Relé 1') }}</option>
                                                <option v-if="switchChannels >= 2" :value="1">{{ t('Relay 2', 'Relé 2') }}</option>
                                            </select>
                                        </template>
                                    </ListRow>
                                    <ListRow v-if="ch.role === 1" :title="t('After power cut', 'Tras corte de luz')">
                                        <template #trailing>
                                            <select v-model.number="ch.power_on" class="row-select">
                                                <option :value="2">{{ t('Last state', 'Último estado') }}</option>
                                                <option :value="0">{{ t('Stay off', 'Apagada') }}</option>
                                                <option :value="1">{{ t('Turn on', 'Encendida') }}</option>
                                            </select>
                                        </template>
                                    </ListRow>
                                    <ListRow :title="t('Lock button', 'Bloquear botón')">
                                        <template #trailing>
                                            <Toggle v-model="ch.locked" :label="t('Lock button', 'Bloquear botón')" />
                                        </template>
                                    </ListRow>
                                </ListSection>
                                <button class="btn btn-prominent block save" type="button" :disabled="savingChannel[ch.channel]" @click="saveChannel(ch)">
                                    <Spinner v-if="savingChannel[ch.channel]" :size="18" style="color: #fff" />
                                    <span v-else>{{ t(`Save button ${ch.channel + 1} & send`, `Guardar botón ${ch.channel + 1} y enviar`) }}</span>
                                </button>
                            </template>
                        </template>

                        <!-- Blind preferences -->
                        <ListSection v-if="Object.keys(devicePrefs).length" :header="t('Preferences', 'Preferencias')">
                            <ListRow v-for="(value, key) in devicePrefs" :key="key" :title="prefLabels[key] ?? key">
                                <template #trailing>
                                    <Toggle v-if="typeof value === 'boolean'" v-model="devicePrefs[key]" :label="prefLabels[key] ?? key" />
                                    <span v-else class="field">
                                        <input
                                            class="row-input trailing"
                                            type="text"
                                            :inputmode="typeof value === 'number' ? 'decimal' : 'text'"
                                            :value="shown(key)"
                                            @change="setPref(key, $event.target.value)"
                                        />
                                        <span v-if="unit(key)" class="unit">{{ unit(key) }}</span>
                                    </span>
                                </template>
                            </ListRow>
                        </ListSection>
                        <button v-if="prefsChanged || savingPrefs" class="btn btn-prominent block save" type="button" :disabled="savingPrefs" @click="savePrefs()">
                            <Spinner v-if="savingPrefs" :size="18" style="color: #fff" />
                            <span v-else>{{ t('Save and send', 'Guardar y enviar') }}</span>
                        </button>
                    </div>

                    <div>
                        <ListSection v-if="Object.keys(deviceMap).length" :header="t('Position on the map', 'Posición en el plano')">
                            <ListRow v-for="(value, key) in deviceMap" :key="key" :title="mapLabels[key] ?? key">
                                <template #trailing>
                                    <input v-model="deviceMap[key]" class="row-input trailing" inputmode="numeric" />
                                </template>
                            </ListRow>
                        </ListSection>
                        <button v-if="mapChanged || savingMap" class="btn btn-prominent block save" type="button" :disabled="savingMap" @click="saveMap()">
                            <Spinner v-if="savingMap" :size="18" style="color: #fff" />
                            <span v-else>{{ t('Save position', 'Guardar posición') }}</span>
                        </button>

                        <!-- Hardware pins (BK7231N 1G / 2G) -->
                        <template v-if="isSwitch && isAdmin">
                            <ListSection :header="t('Hardware pins (BK7231N)', 'Pines de hardware (BK7231N)')">
                                <ListRow :title="showPins ? t('Hide pin map', 'Ocultar pines') : t('Configure 1G/2G GPIO pins', 'Configurar pines GPIO 1G/2G')" clickable chevron @click="showPins = !showPins" />
                                <template v-if="showPins">
                                    <ListRow :title="t('Channels', 'Canales')">
                                        <template #trailing>
                                            <select v-model.number="pinsForm.channels" class="row-select">
                                                <option :value="1">1G</option>
                                                <option :value="2">2G</option>
                                            </select>
                                        </template>
                                    </ListRow>
                                    <ListRow title="LED Net / Backlight / Zero-Cross">
                                        <template #trailing>
                                            <span class="pin-triple">
                                                <input v-model.number="pinsForm.led_net" class="row-input pin" inputmode="numeric" />
                                                <input v-model.number="pinsForm.backlight" class="row-input pin" inputmode="numeric" />
                                                <input v-model.number="pinsForm.zero_cross" class="row-input pin" inputmode="numeric" />
                                            </span>
                                        </template>
                                    </ListRow>
                                    <ListRow :title="t('CH1: Btn / LED / Relay', 'CH1: Botón / LED / Relé')">
                                        <template #trailing>
                                            <span class="pin-triple">
                                                <input v-model.number="pinsForm.btn0" class="row-input pin" inputmode="numeric" />
                                                <input v-model.number="pinsForm.led0" class="row-input pin" inputmode="numeric" />
                                                <input v-model.number="pinsForm.relay0" class="row-input pin" inputmode="numeric" />
                                            </span>
                                        </template>
                                    </ListRow>
                                    <ListRow v-if="pinsForm.channels >= 2" :title="t('CH2: Btn / LED / Relay', 'CH2: Botón / LED / Relé')">
                                        <template #trailing>
                                            <span class="pin-triple">
                                                <input v-model.number="pinsForm.btn1" class="row-input pin" inputmode="numeric" />
                                                <input v-model.number="pinsForm.led1" class="row-input pin" inputmode="numeric" />
                                                <input v-model.number="pinsForm.relay1" class="row-input pin" inputmode="numeric" />
                                            </span>
                                        </template>
                                    </ListRow>
                                </template>
                            </ListSection>
                            <button v-if="showPins" class="btn btn-prominent block save" type="button" :disabled="savingPins" @click="savePins()">
                                <Spinner v-if="savingPins" :size="18" style="color: #fff" />
                                <span v-else>{{ t('Send pins & restart', 'Enviar pines y reiniciar') }}</span>
                            </button>
                        </template>

                        <ListSection header="Firmware" :footer="firmwareList.length ? t('Pick a version and install it over the air.', 'Elige una versión e instálala por OTA.') : t('No compatible firmware uploaded.', 'No hay firmwares compatibles subidos.')">
                            <ListRow
                                v-for="fw in firmwareList"
                                :key="fw.version"
                                :title="fw.name"
                                :subtitle="`v${fw.version} · ${fw.chip}`"
                                small-subtitle
                                clickable
                                @click="selectedFirmware = selectedFirmware === fw.version ? null : fw.version"
                            >
                                <template #trailing>
                                    <span v-if="fw.active" class="badge green">{{ t('Active', 'Activo') }}</span>
                                    <span class="check" :class="{ on: selectedFirmware === fw.version }" />
                                </template>
                            </ListRow>
                        </ListSection>
                        <button v-if="selectedFirmware || flashingFirmware" class="btn btn-prominent block save" type="button" :disabled="flashingFirmware" @click="flashFirmware()">
                            <Spinner v-if="flashingFirmware" :size="18" style="color: #fff" />
                            <span v-else>{{ t('Install', 'Instalar') }} v{{ selectedFirmware }}</span>
                        </button>
                    </div>
                </div>

                <section class="section">
                    <div class="section-header"><span>{{ t('MQTT activity', 'Actividad MQTT') }}</span></div>
                    <DeviceLogs :device-id="selectedDevice.id" />
                </section>
            </div>

            <!-- The list -->
            <div v-else key="list" class="page">
                <header class="page-header">
                    <h1 class="large-title">{{ t('Devices', 'Dispositivos') }}</h1>
                </header>

                <ListSection v-if="pendingDevices.length" :header="t('Not set up', 'Sin configurar')" :footer="t('New switches that have already connected. Pick which one it is on the map.', 'Interruptores nuevos que ya se han conectado. Elige cuál es en el plano.')">
                    <ListRow
                        v-for="d in pendingDevices"
                        :key="d.mac"
                        :title="d.mac"
                        :subtitle="t('Tap to place it', 'Toca para colocarlo')"
                        small-subtitle
                        clickable
                        chevron
                        @click="selectedPending = d"
                    >
                        <template #leading><span class="row-icon" style="background: var(--gray)"><Cpu :size="18" :stroke-width="2" /></span></template>
                    </ListRow>
                </ListSection>

                <div v-if="!groups.length && !pendingDevices.length" class="empty">
                    <Cpu :size="44" :stroke-width="1.5" class="empty-icon" />
                    <h3>{{ t('No devices', 'Sin dispositivos') }}</h3>
                    <p class="subheadline">{{ t('Power on a new switch and it will show up here to set it up.', 'Enciende un interruptor nuevo y aparecerá aquí para configurarlo.') }}</p>
                </div>

                <ListSection v-for="g in groups" :key="g.label" :header="g.label">
                    <ListRow
                        v-for="d in g.devices"
                        :key="d.id"
                        :title="d.name"
                        :subtitle="d.category === 'switches' ? switchSubtitle(d) : (d.locked ? t(`${d.id} · Locked`, `${d.id} · Bloqueado`) : d.id)"
                        small-subtitle
                        :value="d.connection?.online ? '' : t('Offline', 'Sin conexión')"
                        clickable
                        chevron
                        @click="openDevice(d)"
                    >
                        <template #leading>
                            <span class="row-icon dev-icon" :style="{ background: d.connection?.online ? 'var(--accent)' : 'var(--gray)' }">
                                <component :is="g.icon" :size="18" :stroke-width="2" />
                            </span>
                        </template>
                    </ListRow>
                </ListSection>
            </div>
        </Transition>

        <MapPopup :device="selectedPending" @done="onConfigDone" @cancel="selectedPending = null" />
    </div>
</template>

<style scoped>
.bar { margin: 0 0 6px; }
.back { display: inline-flex; align-items: center; gap: 2px; height: 40px; padding: 0 14px 0 8px; border-radius: 999px; font-size: 17px; color: var(--accent); background: var(--fill-3); }
.back:hover { background: var(--fill-2); }
.device-head { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 4px 0 26px; text-align: center; }
.device-icon { width: 72px; height: 72px; display: grid; place-items: center; border-radius: 22px; color: #fff; background: var(--accent); margin-bottom: 6px; }
.badges { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 8px; }
.columns { display: grid; gap: 0 24px; }
@media (min-width: 1100px) { .columns { grid-template-columns: 1fr 1fr; align-items: start; } }
.save { margin: -12px 0 26px; }
.field { display: inline-flex; align-items: center; gap: 4px; max-width: 120px; }
.field .row-input { width: 80px; }
.row-input.wide { width: 160px; }
.row-select {
    max-width: 210px;
    padding: 6px 10px;
    border-radius: 8px;
    border: none;
    background: var(--fill-3);
    color: var(--label);
    font-size: 14px;
}
.pin-triple { display: inline-flex; gap: 6px; }
.row-input.pin { width: 46px; text-align: center; }
.unit { color: var(--label-2); font-size: 15px; }
.check { width: 22px; height: 22px; border-radius: 50%; box-shadow: inset 0 0 0 1.5px var(--label-3); transition: box-shadow 0.2s; }
.check.on { box-shadow: inset 0 0 0 7px var(--accent); }
</style>
