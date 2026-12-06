<script setup>
import { computed, ref } from 'vue'
import { Lightbulb, Lock, Power } from 'lucide-vue-next'

import ListSection from '@ui/ListSection.vue'
import ListRow     from '@ui/ListRow.vue'
import Segmented   from '@ui/Segmented.vue'
import { useDevices } from '@/config/devices'
import { api } from '@/config/api'
import { navigateToDevice } from '@/config/sections'
import { session } from '@/config/user'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

const props = defineProps({ id: { type: String, required: true } })
const emit = defineEmits(['close'])

const store = useDevices()
const isAdmin = computed(() => session.user?.is_admin === true)
const light = computed(() => store.storage.lights?.[props.id])

const isOn = computed(() => !!light.value?.state?.on)
const online = computed(() => !!light.value?.connection?.online)
const locked = computed(() => !!light.value?.locked)
const controlsDisabled = computed(() => locked.value && !isAdmin.value)
const busy = ref(false)
const locking = ref(false)
const savingPowerOn = ref(false)

const masterSwitch = computed(() => {
    const swId = light.value?.master?.switch_id
    return swId ? store.storage.switches?.[swId] : null
})

const masterBinding = computed(() => {
    if (!masterSwitch.value || light.value?.master == null) return null
    return (masterSwitch.value.bindings ?? []).find(b => b.channel === light.value.master.channel) ?? null
})

const linkedSwitches = computed(() => {
    const list = []
    if (light.value?.master?.switch_id) {
        const swId = light.value.master.switch_id
        const sw = store.storage.switches?.[swId]
        list.push({
            switchId: swId,
            name: sw?.name || swId,
            channel: light.value.master.channel ?? 0,
            role: 'master',
            online: sw?.connection?.online ?? online.value,
        })
    }
    for (const sat of light.value?.satellites ?? []) {
        const swId = sat.switch_id
        const sw = store.storage.switches?.[swId]
        list.push({
            switchId: swId,
            name: sw?.name || swId,
            channel: sat.channel ?? 0,
            role: 'satellite',
            online: !!sw?.connection?.online,
        })
    }
    return list
})

const powerOnOptions = computed(() => [
    { value: 2, label: t('Last', 'Último') },
    { value: 0, label: t('Off', 'Apagada') },
    { value: 1, label: t('On', 'Encendida') },
])

const powerOnValue = computed({
    get: () => Number(masterBinding.value?.power_on ?? light.value?.prefs?.power_on ?? 2),
    async set(val) {
        if (!light.value?.master?.switch_id || !masterBinding.value || savingPowerOn.value) return
        savingPowerOn.value = true
        try {
            const swId = light.value.master.switch_id
            const ch = light.value.master.channel ?? 0
            await api.putSwitchChannel(swId, ch, {
                channel: ch,
                name: masterBinding.value.name ?? '',
                light_id: masterBinding.value.light_id ?? props.id,
                role: masterBinding.value.role ?? 1,
                relay_idx: masterBinding.value.relay_idx ?? 0,
                power_on: Number(val),
                locked: !!masterBinding.value.locked,
            })
            await store.update()
            toast(t('Power-on preference saved', 'Preferencia guardada'))
        } catch (e) {
            toast(e.response?.data?.detail ?? t('Couldn’t save preference', 'No se pudo guardar'), 'warning')
        } finally {
            savingPowerOn.value = false
        }
    },
})

async function toggleLight() {
    if (controlsDisabled.value) {
        toast(t('This light is locked', 'Esta luz está bloqueada'), 'warning')
        return
    }
    if (!online.value || busy.value) return
    busy.value = true
    try {
        await api.sendCommand(props.id, 'toggle')
    } catch (e) {
        toast(e.response?.data?.detail ?? t('Couldn’t switch the light', 'No se pudo conmutar la luz'), 'warning')
    } finally {
        busy.value = false
    }
}

async function toggleLock() {
    if (locking.value) return
    const next = !locked.value
    locking.value = true
    try {
        await api.setLocked(props.id, next)
        if (store.storage.lights?.[props.id]) store.storage.lights[props.id].locked = next
        toast(next ? t('Locked', 'Bloqueada') : t('Unlocked', 'Desbloqueada'))
    } catch (e) {
        toast(e.response?.data?.detail ?? t('Couldn’t change the lock', 'No se pudo cambiar el bloqueo'), 'warning')
    } finally {
        locking.value = false
    }
}

function openSwitch(switchId) {
    emit('close')
    navigateToDevice(switchId)
}
</script>

<template>
    <div v-if="light" class="light-control">
        <span v-if="locked" class="badge orange">
            <Lock :size="12" :stroke-width="2.4" />{{ t('Locked by an administrator', 'Bloqueada por un administrador') }}
        </span>

        <div class="stage">
            <button
                type="button"
                class="pill-switch"
                :class="{ on: isOn && online, off: !isOn || !online, disabled: controlsDisabled || !online }"
                :aria-pressed="isOn"
                :aria-label="isOn ? t('Turn off', 'Apagar') : t('Turn on', 'Encender')"
                @click="toggleLight"
            >
                <span class="pill-glow" aria-hidden="true" />
                <span class="pill-thumb">
                    <Lightbulb :size="28" :stroke-width="2" />
                </span>
                <span class="pill-label">
                    {{ !online ? t('Offline', 'Sin conexión') : isOn ? t('On', 'Encendida') : t('Off', 'Apagada') }}
                </span>
            </button>

            <div class="side-actions">
                <button
                    type="button"
                    class="round"
                    :class="{ lit: isOn && online }"
                    :disabled="controlsDisabled || !online || busy"
                    :aria-label="t('Toggle', 'Conmutar')"
                    @click="toggleLight"
                >
                    <Power :size="22" :stroke-width="2.2" />
                </button>
                <button
                    v-if="isAdmin"
                    type="button"
                    class="round lock"
                    :class="{ on: locked }"
                    :disabled="locking"
                    :aria-pressed="locked"
                    :aria-label="locked ? t('Unlock', 'Desbloquear') : t('Lock', 'Bloquear')"
                    :title="locked ? t('Unlock', 'Desbloquear') : t('Lock', 'Bloquear')"
                    @click="toggleLock"
                >
                    <Lock :size="20" :stroke-width="2.2" />
                </button>
            </div>
        </div>

        <ListSection v-if="isAdmin && masterBinding" :header="t('After power cut', 'Tras corte de luz')" class="detail-sec">
            <div class="row seg-row">
                <Segmented v-model="powerOnValue" :options="powerOnOptions" />
            </div>
        </ListSection>

        <ListSection v-if="linkedSwitches.length" :header="t('Linked switches', 'Interruptores vinculados')" class="detail-sec">
            <ListRow
                v-for="sw in linkedSwitches"
                :key="`${sw.switchId}-${sw.channel}`"
                :title="sw.name"
                :subtitle="`${sw.switchId} · ${t(`Button ${sw.channel + 1}`, `Botón ${sw.channel + 1}`)} · ${sw.role === 'master' ? t('Primary', 'Principal') : t('Multi-way', 'Conmutada')}`"
                small-subtitle
                clickable
                chevron
                @click="openSwitch(sw.switchId)"
            >
                <template #leading>
                    <span class="sw-dot" :class="{ on: sw.online }" />
                </template>
            </ListRow>
        </ListSection>
    </div>
</template>

<style>
@media (min-width: 700px) { .sheet:has(.light-control) { max-width: 400px; } }
</style>

<style scoped>
.light-control {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 20px;
    padding: 6px 0 4px;
}
.stage {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 20px;
    padding: 6px 0 4px;
}

.pill-switch {
    position: relative;
    width: 112px;
    height: 204px;
    border-radius: 34px;
    background: var(--fill-3);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: space-between;
    padding: 16px 12px 18px;
    overflow: hidden;
    transition: background 0.35s var(--ease), transform 0.25s var(--spring), box-shadow 0.35s;
}
.pill-switch:active:not(.disabled) { transform: scale(0.96); }
.pill-switch.disabled { opacity: 0.45; cursor: default; }
.pill-switch.on {
    background: linear-gradient(180deg, #ffe066, #ffb300);
    box-shadow: 0 12px 32px color-mix(in srgb, var(--yellow) 45%, transparent), inset 0 1px 0 rgba(255, 255, 255, 0.55);
}
.pill-glow {
    position: absolute;
    inset: 0;
    background: radial-gradient(circle at 50% 25%, rgba(255, 255, 255, 0.5), transparent 65%);
    opacity: 0;
    transition: opacity 0.35s;
    pointer-events: none;
}
.pill-switch.on .pill-glow { opacity: 1; }

.pill-thumb {
    position: relative;
    z-index: 1;
    width: 68px;
    height: 68px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: var(--cell);
    color: var(--label-2);
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.12);
    transform: translateY(96px);
    transition: transform 0.42s var(--spring), background 0.3s, color 0.3s;
}
.pill-switch.on .pill-thumb {
    transform: translateY(0);
    background: #fff;
    color: #e68a00;
}

.pill-label {
    position: relative;
    z-index: 1;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: -0.1px;
    color: var(--label-2);
    transition: color 0.25s, transform 0.35s var(--ease);
}
.pill-switch.off .pill-label { transform: translateY(-136px); }
.pill-switch.on .pill-label { color: #3a2300; }

.side-actions { display: flex; flex-direction: column; gap: 14px; }
.round {
    width: 54px;
    height: 54px;
    display: grid;
    place-items: center;
    border-radius: 50%;
    color: var(--label);
    background: var(--fill-3);
    transition: transform 0.2s var(--spring), background 0.2s, color 0.2s;
}
.round:hover:not(:disabled) { background: var(--fill-2); }
.round:active:not(:disabled) { transform: scale(0.92); }
.round:disabled { opacity: 0.35; cursor: default; }
.round.lit { background: color-mix(in srgb, var(--yellow) 26%, var(--cell)); color: #c77c00; }
.round.lock.on { background: var(--orange); color: #fff; opacity: 1; }

.detail-sec { width: 100%; margin-bottom: 0; }
.seg-row { padding: 10px 14px; }
.seg-row .segmented { width: 100%; }

.sw-dot {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: var(--red);
    margin: 0 6px;
}
.sw-dot.on {
    background: var(--green);
    box-shadow: 0 0 8px var(--green);
}
</style>
