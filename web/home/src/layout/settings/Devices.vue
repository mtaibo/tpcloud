<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ArrowLeftRight, Blinds, ChevronLeft, Cpu, Lightbulb, Lock, Sparkles } from 'lucide-vue-next'

import ListSection from '@ui/ListSection.vue'
import ListRow     from '@ui/ListRow.vue'
import Segmented   from '@ui/Segmented.vue'
import Toggle      from '@ui/Toggle.vue'
import Spinner     from '@ui/Spinner.vue'
import MapPopup    from './MapPopup.vue'
import LightPickerSheet from './LightPickerSheet.vue'
import DeviceLogs  from '@/components/DeviceLogs.vue'

import { useBlueprint } from '@/config/blueprint'
import { useDevices } from '@/config/devices'
import { api } from '@/config/api'
import { roomForPoint } from '@/config/rooms'
import { pendingDeviceId } from '@/config/sections'
import { onEvent } from '@/config/socket'
import { useDeviceDetail } from '@/config/useDeviceDetail'
import { session } from '@/config/user'
import { t } from '@ui/i18n.js'

const store = useDevices()
const map   = useBlueprint()
const isAdmin = computed(() => session.user?.is_admin === true)

// ---- List ----

const pendingDevices  = ref([])
const selectedPending = ref(null)
const lightPickerOpen = ref(false)

async function fetchPending() {
    try { pendingDevices.value = (await api.getPending()).map(mac => ({ mac })) }
    catch (e) { console.error('TPHome - Error fetching pending devices:', e) }
}
function onConfigDone() { selectedPending.value = null; fetchPending(); store.setup() }

onMounted(fetchPending)
onUnmounted(onEvent('device_pending', fetchPending))

function lightName(lightId) {
    if (!lightId) return ''
    return store.storage.lights?.[lightId]?.name ?? lightId
}

function lightIsOn(lightId) {
    if (!lightId) return false
    const l = store.storage.lights?.[lightId]
    return !!(l?.connection?.online && l?.state?.on)
}

function switchSubtitle(sw) {
    const parts = [sw.id, `${sw.channels ?? 1}G`]
    const targets = (sw.bindings ?? [])
        .filter(b => b.role !== 0 && b.light_id)
        .map(b => {
            const label = b.name || lightName(b.light_id)
            return b.role === 2 ? `${label} (${t('multi-way', 'conmutada')})` : label
        })
    if (targets.length) parts.push(targets.join(', '))
    if (sw.locked) parts.push(t('Locked', 'Bloqueado'))
    if (sw.connection?.online && !sw.config_synced) parts.push(t('Pending sync', 'Pendiente de aplicar'))
    return parts.join(' · ')
}

function sceneName(sceneId) {
    if (!sceneId) return ''
    const found = (store.scenes ?? []).find(s => s.id === Number(sceneId))
    return found ? found.name : `#${sceneId}`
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
    switchName, switchChannels, switchModelChanged, switchMetaChanged, savingSwitch,
    activeChannel, channelForms, channelsChanged, savingChannels, fixingRelays,
    showPins, savingPins, pinsForm,
    prefLabels, mapLabels, timeKeys, percentKeys,
    prefsChanged, mapChanged,
    applyPresetPins,
    open: openDevice, close: closeDevice,
    ping, getInfo, reboot, toggleLock, resetPosition, deleteDevice,
    savePrefs, saveMap, saveSwitchMeta, saveChannels, fixSwappedRelays, applyMultiWayFix, savePins, flashFirmware,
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

// Options for Apple Segmented controls
const modelOptions = computed(() => [
    { value: 1, label: t('Bseed 1G (1 btn)', 'Bseed 1G (1 botón)') },
    { value: 2, label: t('Bseed 2G (2 btns)', 'Bseed 2G (2 botones)') },
])

const roleOptions = computed(() => [
    { value: 1, label: t('Primary', 'Principal') },
    { value: 2, label: t('Multi-way', 'Conmutada') },
    { value: 0, label: t('Off', 'Sin usar') },
])

const powerOnOptions = computed(() => [
    { value: 2, label: t('Last', 'Último') },
    { value: 0, label: t('Off', 'Apagada') },
    { value: 1, label: t('On', 'Encendida') },
])

const activeForm = computed(() => channelForms.value[activeChannel.value] ?? null)

const hasSwappedRelays = computed(() => {
    if (!isSwitch.value || channelForms.value.length < 2) return false
    const [ch0, ch1] = channelForms.value
    return (Number(ch0?.role) === 1 && Number(ch0?.relay_idx) === 1)
        || (Number(ch1?.role) === 1 && Number(ch1?.relay_idx) === 0)
})

const hasMultiWayOnButton1 = computed(() => {
    if (!isSwitch.value || channelForms.value.length < 2 || hasSwappedRelays.value) return false
    const ch0 = channelForms.value[0]
    return Number(ch0?.role) === 2 && !!ch0?.light_id
})

// Computes the exact hardware + software plan to fix a Bseed 2G whose Button 1 is Multi-way:
// - 'local-move': Button 2 is already Primary (R2) -> move L2 -> L1 on this switch and swap B1 <-> B2.
// - 'promote-from-master': Both buttons are Multi-way (or B2 is Off) -> move one lamp's wire from its
//   current master switch to L1 here and promote it to Primary (R1) on Button 1, demoting the master to Multi-way.
const multiWayFixPlan = computed(() => {
    if (!hasMultiWayOnButton1.value) return null
    const [ch0, ch1] = channelForms.value

    if (Number(ch1?.role) === 1 && ch1?.light_id) {
        return {
            kind:           'local-move',
            pickChannel:    1,
            lightId:        ch1.light_id,
            lightName:      lightName(ch1.light_id),
            otherLightName: lightName(ch0.light_id),
        }
    }

    const candidates = [ch0, ch1]
        .filter(c => Number(c?.role) === 2 && c?.light_id)
        .map(c => {
            const masterInfo = store.storage.lights?.[c.light_id]?.master
            const masterSw = masterInfo?.switch_id ? store.storage.switches?.[masterInfo.switch_id] : null
            if (!masterSw || masterSw.id === selectedDevice.value?.id) return null
            const masterBinding = (masterSw.bindings ?? []).find(b => b.channel === masterInfo.channel)
            const masterRelayIdx = masterBinding && masterBinding.relay_idx !== 255
                ? Number(masterBinding.relay_idx)
                : Number(masterInfo.channel ?? 0)
            // Prefer demoting channel 1 on a 2G master (leaves master as Primary B1 + Multi-way B2 -> 0 warnings)
            // or a 1G master (1G has an independent LED pin on P20 -> 0 warnings).
            const score = Number(masterSw.channels ?? 1) === 1
                ? 2
                : (Number(masterInfo.channel) === 1 ? 3 : 1)
            return {
                kind:             'promote-from-master',
                score,
                pickChannel:      c.channel,
                lightId:          c.light_id,
                lightName:        lightName(c.light_id),
                masterSwitchId:   masterSw.id,
                masterSwitchName: masterSw.name || masterSw.id,
                masterTerminal:   `L${masterRelayIdx + 1}`,
                masterClean:      score >= 2,
            }
        })
        .filter(Boolean)
        .sort((a, b) => b.score - a.score)

    return candidates[0] ?? null
})

const hardwareLedWarning = computed(() => {
    if (!isSwitch.value || channelForms.value.length < 2) return ''
    if (hasSwappedRelays.value) {
        return t(
            'Hardware note (Bseed 2G): Button 1’s LED is physically tied to Relay 1 (P24). With swapped relays, LED 1 follows Relay 1 rather than Button 1. You can fix this in software (no rewiring needed; swaps Button 1 ↔ Button 2) or physically swap terminals L1 ↔ L2.',
            'Nota de hardware (Bseed 2G): el LED del Botón 1 está ligado físicamente al Relé 1 (P24). Con los relés invertidos, el LED 1 sigue al Relé 1 en vez de al Botón 1. Puedes corregirlo por software (sin tocar cables; intercambia Botón 1 ↔ Botón 2) o cruzar físicamente los bornes L1 ↔ L2.'
        )
    }
    if (hasMultiWayOnButton1.value) {
        const plan = multiWayFixPlan.value
        if (plan?.kind === 'local-move') {
            return t(
                `Hardware note (Bseed 2G): Button 1’s LED is wired to Relay 1 (P24), so Button 1 cannot show status LED in multi-way mode. Rewiring required: move “${plan.lightName}” from terminal L2 to L1 on this switch, then apply the fix so Button 1 is Primary (R1) and Button 2 is Multi-way (P22).`,
                `Nota de hardware (Bseed 2G): el LED del Botón 1 va conectado físicamente al Relé 1 (P24), así que el Botón 1 no enciende LED en modo conmutada. Requiere cambiar cableado: mueve el cable de «${plan.lightName}» del borne L2 al borne L1 en este interruptor y después aplica el cambio para dejar Botón 1 en Principal (R1) y Botón 2 en Conmutada (P22).`
            )
        }
        if (plan?.kind === 'promote-from-master') {
            return t(
                `Hardware note (Bseed 2G): Button 1’s LED is wired to Relay 1 (P24), so Button 1 cannot show status LED in multi-way mode. Rewiring required: move the lamp wire of “${plan.lightName}” from terminal ${plan.masterTerminal} of ${plan.masterSwitchName} (${plan.masterSwitchId}) to terminal L1 of this switch, then apply the fix to alternate Primary (B1) + Multi-way (B2) on both switches.`,
                `Nota de hardware (Bseed 2G): el LED del Botón 1 va conectado físicamente al Relé 1 (P24), así que el Botón 1 no enciende LED en modo conmutada. Requiere cambiar cableado: mueve el cable de «${plan.lightName}» del borne ${plan.masterTerminal} de ${plan.masterSwitchName} (${plan.masterSwitchId}) al borne L1 de este interruptor y después aplica el cambio para alternar Principal (B1) + Conmutada (B2) en ambos interruptores.`
            )
        }
        return t(
            'Hardware note (Bseed 2G): Button 1’s LED is wired to Relay 1 (P24), so Button 1 cannot show status LED in multi-way mode. Put the multi-way light on Button 2 (P22) if you want status LED feedback.',
            'Nota de hardware (Bseed 2G): el LED del Botón 1 va conectado físicamente al Relé 1 (P24), así que el Botón 1 no enciende LED en modo conmutada. Si quieres LED de estado, pon la conmutada en el Botón 2 (P22).'
        )
    }
    return ''
})

function onTargetLightChanged(ch) {
    if (!ch.light_id) {
        ch.role = 0
        return
    }
    const target = store.storage.lights?.[ch.light_id]
    const otherMaster = target?.master?.switch_id && target.master.switch_id !== selectedDevice.value?.id
    if (ch.role === 0) {
        ch.role = otherMaster ? 2 : 1
    }
}

function buttonExplanation(ch) {
    if (!ch) return ''
    if (!ch.light_id || ch.role === 0) {
        return t('This button is disabled and does nothing when touched.', 'Este botón está desactivado y no hace nada al pulsarlo.')
    }
    const name = lightName(ch.light_id)
    const light = store.storage.lights?.[ch.light_id]
    if (ch.role === 1) {
        const sats = (light?.satellites ?? []).map(s => s.switch_id)
        const satNote = sats.length
            ? t(` Also receives commands from ${sats.join(', ')}.`, ` También recibe pulsaciones de ${sats.join(', ')}.`)
            : ''
        return t(`Drives Relay ${Number(ch.relay_idx) + 1} to switch “${name}” directly.${satNote}`, `Acciona el Relé ${Number(ch.relay_idx) + 1} para controlar «${name}» directamente.${satNote}`)
    }
    const masterId = light?.master?.switch_id
    return masterId && masterId !== selectedDevice.value?.id
        ? t(`Multi-way button: toggles “${name}” wirelessly via ${masterId} without using a local relay.`, `Conmutada: enciende y apaga «${name}» a través de ${masterId} sin usar relé local.`)
        : t(`Multi-way button: sends commands to the primary switch of “${name}”.`, `Conmutada: envía órdenes al interruptor principal de «${name}».`)
}

function onLightPicked(lightId) {
    if (!activeForm.value) return
    activeForm.value.light_id = lightId || ''
    onTargetLightChanged(activeForm.value)
}

function lightRoom(lightId) {
    if (!lightId) return ''
    const l = store.storage.lights?.[lightId]
    return l ? roomForPoint(l.map, map.storage, lightId) : ''
}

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
                        <span v-if="isSwitch" class="badge blue">Bseed {{ live.channels ?? 1 }}G</span>
                        <span v-if="live.hardware?.firmware_version" class="mono secondary">v{{ live.hardware.firmware_version }}</span>
                        <span class="badge" :class="live.connection?.online ? 'green' : 'red'">{{ live.connection?.online ? t('Online', 'Conectado') : t('Offline', 'Sin conexión') }}</span>
                        <span v-if="isSwitch" class="badge" :class="live.config_synced ? 'green' : 'orange'">
                            {{ live.config_synced ? t('Synced', 'Sincronizado') : t('Pending sync', 'Pendiente de aplicar') }}
                        </span>
                        <span v-if="locked" class="badge orange">{{ t('Locked', 'Bloqueado') }}</span>
                    </div>
                </header>

                <div class="columns">
                    <div>
                        <!-- Light Switch: Model & Identity -->
                        <template v-if="isSwitch && isAdmin">
                            <ListSection
                                :header="t('Switch & model', 'Interruptor y modelo')"
                                :footer="switchModelChanged ? t('Changing between 1G and 2G automatically sends the verified Bseed GPIO pins.', 'Cambiar entre 1G y 2G envía automáticamente el mapa de pines verificado de Bseed.') : ''"
                            >
                                <ListRow :title="t('Name', 'Nombre')">
                                    <template #trailing>
                                        <input v-model="switchName" class="row-input trailing wide" type="text" :placeholder="selectedDevice.id" />
                                    </template>
                                </ListRow>
                                <div class="row seg-row">
                                    <Segmented v-model="switchChannels" :options="modelOptions" />
                                </div>
                            </ListSection>
                            <button
                                v-if="switchMetaChanged || savingSwitch"
                                class="btn btn-prominent block save"
                                type="button"
                                :disabled="savingSwitch"
                                @click="saveSwitchMeta()"
                            >
                                <Spinner v-if="savingSwitch" :size="18" style="color: #fff" />
                                <span v-else-if="switchModelChanged">
                                    {{ t(`Apply Bseed ${switchChannels}G & send pins`, `Aplicar Bseed ${switchChannels}G y enviar pines`) }}
                                </span>
                                <span v-else>{{ t('Save name', 'Guardar nombre') }}</span>
                            </button>

                            <!-- Visual Bseed Faceplate + Per-button editor -->
                            <section v-if="channelForms.length" class="section">
                                <div class="section-header">
                                    <span>{{ t('Buttons', 'Botones') }}</span>
                                </div>

                                <div class="faceplate" :class="{ dual: channelForms.length === 2 }">
                                    <button
                                        v-for="ch in channelForms"
                                        :key="ch.channel"
                                        type="button"
                                        class="pad"
                                        :class="{
                                            selected: activeChannel === ch.channel,
                                            lit: ch.role !== 0 && lightIsOn(ch.light_id),
                                            disabled: !ch.light_id || ch.role === 0,
                                        }"
                                        @click="activeChannel = ch.channel"
                                    >
                                        <div class="pad-top">
                                            <span class="pad-num">{{ t(`Button ${ch.channel + 1}`, `Botón ${ch.channel + 1}`) }}</span>
                                            <span v-if="ch.role === 1 && channelForms.length === 2" class="pad-relay">R{{ Number(ch.relay_idx) + 1 }}</span>
                                            <Lock v-if="ch.locked" :size="13" :stroke-width="2.4" class="pad-lock" />
                                        </div>
                                        <span class="pad-ring"><Lightbulb :size="20" :stroke-width="2" /></span>
                                        <span class="pad-name">
                                            {{ ch.name || lightName(ch.light_id) || t('Unassigned', 'Sin asignar') }}
                                        </span>
                                        <span class="pad-role">
                                            {{ !ch.light_id || ch.role === 0 ? t('Disabled', 'Desactivado') : ch.role === 1 ? t('Primary', 'Principal') : t('Multi-way', 'Conmutada') }}
                                        </span>
                                        <span v-if="ch.scene_id" class="pad-scene">
                                            <Sparkles :size="11" :stroke-width="2.2" />
                                            <span>{{ sceneName(ch.scene_id) }}</span>
                                        </span>
                                    </button>
                                </div>
                                <div v-if="hardwareLedWarning" class="hw-warn">
                                    <p>{{ hardwareLedWarning }}</p>
                                    <button
                                        v-if="hasSwappedRelays"
                                        type="button"
                                        class="hw-warn-btn"
                                        :disabled="fixingRelays"
                                        @click="fixSwappedRelays()"
                                    >
                                        <Spinner v-if="fixingRelays" :size="14" style="color: currentColor" />
                                        <template v-else>
                                            <ArrowLeftRight :size="14" :stroke-width="2.2" />
                                            <span>{{ t('Fix error (no rewiring · swap buttons & relays)', 'Corregir error (sin tocar cables · intercambiar botones y relés)') }}</span>
                                        </template>
                                    </button>
                                    <button
                                        v-else-if="multiWayFixPlan"
                                        type="button"
                                        class="hw-warn-btn"
                                        :disabled="fixingRelays"
                                        @click="applyMultiWayFix(multiWayFixPlan)"
                                    >
                                        <Spinner v-if="fixingRelays" :size="14" style="color: currentColor" />
                                        <template v-else>
                                            <ArrowLeftRight :size="14" :stroke-width="2.2" />
                                            <span>
                                                {{ multiWayFixPlan.kind === 'local-move'
                                                    ? t('Fix error (requires moving cable L2 → L1)', 'Corregir error (requiere mover cable L2 → L1)')
                                                    : t(`Fix error (requires moving cable ${multiWayFixPlan.masterTerminal} → L1)`, `Corregir error (requiere mover cable ${multiWayFixPlan.masterTerminal} → L1)`) }}
                                            </span>
                                        </template>
                                    </button>
                                </div>
                            </section>

                            <template v-if="activeForm">
                                <ListSection
                                    :header="channelForms.length === 2 ? t(`Button ${activeForm.channel + 1} settings`, `Ajustes del botón ${activeForm.channel + 1}`) : t('Button settings', 'Ajustes del botón')"
                                    :footer="buttonExplanation(activeForm)"
                                >
                                    <ListRow
                                        :title="t('Light', 'Luz controlada')"
                                        :subtitle="activeForm.light_id ? `${lightName(activeForm.light_id)} · ${lightRoom(activeForm.light_id)}` : ''"
                                        small-subtitle
                                        clickable
                                        chevron
                                        @click="lightPickerOpen = true"
                                    >
                                        <template #trailing>
                                            <span class="select-link">{{ t('Select', 'Seleccionar') }}</span>
                                        </template>
                                    </ListRow>
                                    <div class="row seg-block">
                                        <span class="seg-label">{{ t('Mode', 'Modo') }}</span>
                                        <Segmented v-model="activeForm.role" :options="roleOptions" />
                                    </div>
                                    <div v-if="activeForm.role === 1" class="row seg-block">
                                        <span class="seg-label">{{ t('After power cut', 'Tras corte de luz') }}</span>
                                        <Segmented v-model="activeForm.power_on" :options="powerOnOptions" />
                                    </div>
                                    <ListRow
                                        :title="t('Hold 2 s (scene)', 'Mantener 2 s (escena)')"
                                        :subtitle="activeForm.scene_id ? t('Red LED lights at 2 s; release runs scene without toggling this light.', 'A los 2 s se enciende el LED rojo; al soltar lanza la escena sin tocar esta luz.') : ''"
                                        small-subtitle
                                    >
                                        <template #trailing>
                                            <select
                                                class="row-select"
                                                :value="activeForm.scene_id ?? ''"
                                                @change="activeForm.scene_id = $event.target.value ? Number($event.target.value) : null"
                                            >
                                                <option value="">{{ t('None', 'Ninguna') }}</option>
                                                <option v-for="sc in store.scenes" :key="sc.id" :value="sc.id">
                                                    #{{ sc.id }} · {{ sc.name }}
                                                </option>
                                            </select>
                                        </template>
                                    </ListRow>
                                    <ListRow :title="t('Lock this button', 'Bloquear este botón')">
                                        <template #trailing>
                                            <Toggle v-model="activeForm.locked" :label="t('Lock this button', 'Bloquear este botón')" />
                                        </template>
                                    </ListRow>
                                    <ListRow :title="t('Custom label', 'Etiqueta')">
                                        <template #trailing>
                                            <input
                                                v-model="activeForm.name"
                                                class="row-input trailing wide"
                                                type="text"
                                                :placeholder="lightName(activeForm.light_id) || t('Optional', 'Opcional')"
                                            />
                                        </template>
                                    </ListRow>
                                </ListSection>

                                <button
                                    v-if="channelsChanged || savingChannels"
                                    class="btn btn-prominent block save"
                                    type="button"
                                    :disabled="savingChannels"
                                    @click="saveChannels()"
                                >
                                    <Spinner v-if="savingChannels" :size="18" style="color: #fff" />
                                    <span v-else>{{ t('Save buttons & send', 'Guardar botones y enviar') }}</span>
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

                        <!-- Hardware GPIO pins (advanced, with 1-click Bseed 1G/2G presets) -->
                        <template v-if="isSwitch && isAdmin">
                            <ListSection
                                :header="t('Hardware pins', 'Pines de hardware')"
                                :footer="showPins ? t('Use 255 for unused pins. Pick a preset above to fill the verified Bseed T34 wiring.', 'Usa 255 para pines sin usar. Elige un preset arriba para cargar el mapa verificado de Bseed T34.') : ''"
                            >
                                <ListRow
                                    :title="showPins ? t('Hide advanced GPIO pins', 'Ocultar pines GPIO avanzados') : t('Advanced GPIO pin map', 'Pines GPIO avanzados')"
                                    :value="`${pinsForm.channels}G`"
                                    clickable
                                    chevron
                                    @click="showPins = !showPins"
                                />
                                <template v-if="showPins">
                                    <div class="row preset-row">
                                        <span class="seg-label">{{ t('Load preset', 'Cargar preset') }}</span>
                                        <div class="preset-pills">
                                            <button type="button" class="preset-btn" :class="{ on: pinsForm.channels === 1 }" @click="applyPresetPins(1)">Bseed 1G</button>
                                            <button type="button" class="preset-btn" :class="{ on: pinsForm.channels === 2 }" @click="applyPresetPins(2)">Bseed 2G</button>
                                        </div>
                                    </div>
                                    <ListRow :title="t('Net LED / Backlight / Zero-Cross', 'LED red / Fondo / Paso por cero')">
                                        <template #trailing>
                                            <span class="pin-triple">
                                                <input v-model.number="pinsForm.led_net" class="row-input pin" inputmode="numeric" title="LED Net" />
                                                <input v-model.number="pinsForm.backlight" class="row-input pin" inputmode="numeric" title="Backlight" />
                                                <input v-model.number="pinsForm.zero_cross" class="row-input pin" inputmode="numeric" title="Zero-Cross" />
                                            </span>
                                        </template>
                                    </ListRow>
                                    <ListRow :title="t('Btn 1 / LED 1 / Relay 1', 'Botón 1 / LED 1 / Relé 1')">
                                        <template #trailing>
                                            <span class="pin-triple">
                                                <input v-model.number="pinsForm.btn0" class="row-input pin" inputmode="numeric" />
                                                <input v-model.number="pinsForm.led0" class="row-input pin" inputmode="numeric" />
                                                <input v-model.number="pinsForm.relay0" class="row-input pin" inputmode="numeric" />
                                            </span>
                                        </template>
                                    </ListRow>
                                    <ListRow v-if="pinsForm.channels >= 2" :title="t('Btn 2 / LED 2 / Relay 2', 'Botón 2 / LED 2 / Relé 2')">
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
                            <button v-if="showPins" class="btn btn-bordered block save" type="button" :disabled="savingPins" @click="savePins()">
                                <Spinner v-if="savingPins" :size="18" />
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
        <LightPickerSheet
            v-model:open="lightPickerOpen"
            :model-value="activeForm?.light_id || ''"
            :switch-id="selectedDevice?.id || ''"
            :title="activeForm && channelForms.length === 2 ? t(`Light for button ${activeForm.channel + 1}`, `Luz del botón ${activeForm.channel + 1}`) : t('Select light', 'Seleccionar luz')"
            @select="onLightPicked"
        />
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
.row-input.wide { width: 170px; }

.seg-row { padding: 10px 14px; }
.seg-row .segmented { width: 100%; }
.seg-block { flex-direction: column; align-items: stretch; gap: 8px; padding: 12px 16px; }
.seg-block .segmented { width: 100%; }
.seg-label { font-size: 13px; font-weight: 600; color: var(--label-2); }

.faceplate {
    display: grid;
    grid-template-columns: 1fr;
    gap: 12px;
}
.faceplate.dual { grid-template-columns: 1fr 1fr; }
.pad {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 7px;
    padding: 14px 14px 16px;
    border-radius: 24px;
    background: var(--cell);
    box-shadow: 0 0 0 0.5px var(--separator);
    text-align: center;
    transition: box-shadow 0.2s, background 0.25s, transform 0.2s var(--spring);
}
.pad:active { transform: scale(0.98); }
.pad.selected {
    box-shadow: 0 0 0 2px var(--accent);
}
.pad.lit {
    background: linear-gradient(145deg, color-mix(in srgb, var(--yellow) 18%, var(--cell)), var(--cell));
}
.pad.disabled { opacity: 0.6; }
.pad-top { width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.pad-num { font-size: 11.5px; font-weight: 700; color: var(--label-2); text-transform: uppercase; letter-spacing: 0.2px; }
.pad-relay { padding: 1px 6px; border-radius: 999px; font-size: 10.5px; font-weight: 700; background: var(--fill-3); color: var(--label-2); margin-left: auto; }
.pad-lock { color: var(--orange); }
.pad-ring {
    width: 44px;
    height: 44px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: var(--fill-3);
    color: var(--label-2);
    transition: background 0.25s, color 0.25s, box-shadow 0.25s;
}
.pad.lit .pad-ring {
    background: linear-gradient(180deg, #ffe066, #ffb800);
    color: #3a2300;
    box-shadow: 0 4px 14px color-mix(in srgb, var(--yellow) 45%, transparent);
}
.pad-name { font-size: 15px; font-weight: 600; color: var(--label); line-height: 1.25; }
.pad-role { font-size: 12px; color: var(--label-2); }
.pad-scene {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    background: color-mix(in srgb, var(--accent) 14%, var(--fill-3));
    color: var(--accent);
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.hw-warn {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin: 10px 4px 0;
    padding: 12px 14px;
    border-radius: 16px;
    font-size: 12.5px;
    line-height: 1.4;
    color: var(--orange);
    background: color-mix(in srgb, var(--orange) 10%, var(--cell));
    box-shadow: 0 0 0 0.5px color-mix(in srgb, var(--orange) 30%, var(--separator));
}
.hw-warn p { margin: 0; }
.hw-warn-btn {
    align-self: flex-start;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 32px;
    padding: 6px 13px;
    border-radius: 999px;
    font-size: 13px;
    font-weight: 600;
    line-height: 1.25;
    text-align: left;
    color: #fff;
    background: var(--orange);
    transition: opacity 0.15s, transform 0.15s;
}
.hw-warn-btn:hover { opacity: 0.9; }
.hw-warn-btn:active { transform: scale(0.97); }
.hw-warn-btn:disabled { opacity: 0.55; }
.row-select {
    max-width: 185px;
    padding: 6px 10px;
    border-radius: 10px;
    border: 0.5px solid var(--separator);
    background: var(--fill-4);
    color: var(--label);
    font-size: 14px;
    font-weight: 500;
}

.select-link {
    font-size: 16px;
    font-weight: 600;
    color: #d48a00;
}
@media (prefers-color-scheme: dark) {
    .select-link { color: var(--yellow); }
}

.preset-row { justify-content: space-between; padding: 10px 18px; }
.preset-pills { display: flex; gap: 8px; }
.preset-btn {
    height: 30px;
    padding: 0 12px;
    border-radius: 999px;
    font-size: 13px;
    font-weight: 600;
    color: var(--label);
    background: var(--fill-3);
    transition: background 0.15s, color 0.15s;
}
.preset-btn:hover { background: var(--fill-2); }
.preset-btn.on { background: var(--accent); color: #fff; }

.pin-triple { display: inline-flex; gap: 6px; }
.row-input.pin { width: 46px; text-align: center; padding: 4px; border-radius: 8px; background: var(--fill-4); }
.unit { color: var(--label-2); font-size: 15px; }
.check { width: 22px; height: 22px; border-radius: 50%; box-shadow: inset 0 0 0 1.5px var(--label-3); transition: box-shadow 0.2s; }
.check.on { box-shadow: inset 0 0 0 7px var(--accent); }
</style>
