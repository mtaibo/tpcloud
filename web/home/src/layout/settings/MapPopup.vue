<script setup>
import { computed, ref, watch } from 'vue'
import { Lightbulb, X } from 'lucide-vue-next'

import Sheet from '@ui/Sheet.vue'
import Segmented from '@ui/Segmented.vue'
import ListSection from '@ui/ListSection.vue'
import ListRow from '@ui/ListRow.vue'
import Plan from '@/components/blueprint/Plan.vue'

import { useBlueprint } from '@/config/blueprint'
import { queueAutoPins, useDevices } from '@/config/devices'
import { SWITCH_PRESETS } from '@/config/presets'
import { api } from '@/config/api'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

// Guided setup for a new switch: tap a blind or light on the floor plan.
// For lights, choose Bseed 1G or 2G, tap lights on the plan to assign each button,
// and Master/Satellite roles are auto-detected (with Bseed 2G pins queued automatically).
const props = defineProps({ device: { type: Object, default: null } })
const emit = defineEmits(['done', 'cancel'])

const map   = useBlueprint()
const store = useDevices()

const pickedBlindId  = ref(null)
const switchChannels = ref(1)
const activeSlot     = ref(0) // 0 = Button 1, 1 = Button 2
const slots          = ref([
    { lightId: '', role: 1 },
    { lightId: '', role: 1 },
])
const switchName       = ref('')
const nameTouched      = ref(false)
const busy             = ref(false)

const open = computed({
    get: () => !!props.device,
    set: v => { if (!v) emit('cancel') },
})

const categoryOf = id => ['blinds', 'lights'].find(cat => id in (store.storage[cat] ?? {}))
const isLightMode = computed(() => !pickedBlindId.value && !!slots.value[0].lightId)
const canConfirm = computed(() => !!pickedBlindId.value || !!slots.value[0].lightId)

const pickedPrimary = computed(() => pickedBlindId.value || slots.value[0].lightId || null)
const pickedSecondary = computed(() => (switchChannels.value === 2 ? (slots.value[1].lightId || null) : null))

const channelOptions = computed(() => [
    { value: 1, label: t('Bseed 1G (1 btn)', 'Bseed 1G (1 botón)') },
    { value: 2, label: t('Bseed 2G (2 btns)', 'Bseed 2G (2 botones)') },
])

const roleOptions = computed(() => [
    { value: 1, label: t('Primary (load)', 'Principal (carga)') },
    { value: 2, label: t('Multi-way', 'Conmutada') },
])

function lightInfo(id) {
    return id ? store.storage.lights?.[id] ?? null : null
}

function nextSwitchId(lightId) {
    const zone = lightId.slice(1, 3)
    const taken = new Set(Object.keys(store.storage.switches ?? {}))
    for (let n = 1; n <= 99; n++) {
        const candidate = `S${zone}${String(n).padStart(2, '0')}`
        if (!taken.has(candidate)) return candidate
    }
    return `S${zone}99`
}

const resolvedSwitchId = computed(() => {
    if (pickedBlindId.value) return pickedBlindId.value
    const first = slots.value[0]
    if (!first.lightId) return null
    const alreadyTaken = first.lightId in (store.storage.switches ?? {})
    if (switchChannels.value === 1 && first.role === 1 && !alreadyTaken) {
        return first.lightId
    }
    return nextSwitchId(first.lightId)
})

function suggestName() {
    if (nameTouched.value) return
    const l1 = lightInfo(slots.value[0].lightId)
    if (!l1) return
    if (switchChannels.value === 2 && slots.value[1].lightId) {
        const l2 = lightInfo(slots.value[1].lightId)
        if (l2 && l2.name !== l1.name) {
            switchName.value = `${l1.name} y ${l2.name}`
            return
        }
    }
    switchName.value = slots.value[0].role === 2
        ? `${l1.name} (${t('multi-way', 'conmutada')})`
        : l1.name
}

function onPick(id) {
    const cat = categoryOf(id)
    if (cat === 'blinds') {
        pickedBlindId.value = id
        slots.value[0] = { lightId: '', role: 1 }
        slots.value[1] = { lightId: '', role: 1 }
        return
    }
    if (cat !== 'lights') return
    pickedBlindId.value = null

    const targetIdx = switchChannels.value === 2 ? activeSlot.value : 0
    const light = lightInfo(id)
    slots.value[targetIdx] = {
        lightId: id,
        role: light?.master ? 2 : 1,
    }

    // In 2G mode, once Button 1 is picked, advance focus straight to Button 2 if empty.
    if (switchChannels.value === 2 && targetIdx === 0 && !slots.value[1].lightId) {
        activeSlot.value = 1
    }
    suggestName()
}

function clearSecondSlot() {
    slots.value[1] = { lightId: '', role: 1 }
    activeSlot.value = 0
    suggestName()
}

watch(switchChannels, ch => {
    if (ch === 1) activeSlot.value = 0
    else if (slots.value[0].lightId && !slots.value[1].lightId) activeSlot.value = 1
    suggestName()
})

const currentSlot = computed(() => slots.value[switchChannels.value === 2 ? activeSlot.value : 0])
const currentLight = computed(() => lightInfo(currentSlot.value.lightId))
const roleHelpText = computed(() => {
    const l = currentLight.value
    if (!l) return t('Tap a light on the floor plan to assign it to this button.', 'Toca una luz en el plano para asignarla a este botón.')
    if (currentSlot.value.role === 2) {
        return l.master?.switch_id
            ? t(`“${l.name}” is wired to ${l.master.switch_id}. This button will toggle it wirelessly (multi-way).`, `«${l.name}» ya tiene interruptor principal (${l.master.switch_id}). Este botón actuará como conmutada.`)
            : t('Sends on/off commands to the primary switch without using a local relay.', 'Controla la luz a través del interruptor principal sin accionar relé local.')
    }
    return l.master?.switch_id
        ? t(`Replaces ${l.master.switch_id} as the primary switch wired to “${l.name}”.`, `Sustituirá a ${l.master.switch_id} como interruptor principal con la carga de «${l.name}».`)
        : t(`Controls the lamp of “${l.name}” directly through this switch’s relay.`, `Acciona directamente el relé de «${l.name}».`)
})

async function confirm() {
    if (!canConfirm.value) return
    busy.value = true
    try {
        if (pickedBlindId.value) {
            const blind = store.storage.blinds[pickedBlindId.value]
            await api.configurePending(props.device.mac, pickedBlindId.value, blind.prefs)
            toast(t(`${props.device.mac} is now ${blind.name}`, `${props.device.mac} es ahora ${blind.name}`))
        } else {
            const swId = resolvedSwitchId.value
            const s0 = slots.value[0]
            const l0 = lightInfo(s0.lightId)
            const bindings = [{
                channel:   0,
                name:      l0?.name ?? '',
                light_id:  s0.lightId,
                role:      Number(s0.role),
                relay_idx: Number(s0.role) === 1 ? 0 : 255,
                power_on:  2,
                locked:    false,
            }]
            if (switchChannels.value === 2) {
                const s1 = slots.value[1]
                const l1 = lightInfo(s1.lightId)
                const role2 = s1.lightId ? Number(s1.role) : 0
                bindings.push({
                    channel:   1,
                    name:      l1?.name ?? '',
                    light_id:  s1.lightId || null,
                    role:      role2,
                    relay_idx: role2 === 1 ? 1 : 255,
                    power_on:  2,
                    locked:    false,
                })
            }

            const finalName = switchName.value.trim() || l0?.name || swId
            await api.configurePending(props.device.mac, swId, {}, {
                name:     finalName,
                channels: switchChannels.value,
                bindings,
            })

            if (switchChannels.value === 2) {
                queueAutoPins(swId, SWITCH_PRESETS[2].pins)
                toast(t(`${finalName} set up. Bseed 2G pins will apply automatically when it reconnects.`, `${finalName} configurado. Los pines Bseed 2G se aplicarán solos al reconectar.`))
            } else {
                toast(t(`${props.device.mac} is now ${finalName}`, `${props.device.mac} es ahora ${finalName}`))
            }
        }
        emit('done')
    } catch (e) {
        console.error('TPHome - Config error:', e)
        toast(e.response?.data?.detail ?? t('Couldn’t set it up', 'No se pudo configurar'), 'warning')
    } finally {
        busy.value = false
    }
}

watch(() => props.device, async d => {
    pickedBlindId.value = null
    switchChannels.value = 1
    activeSlot.value = 0
    slots.value = [{ lightId: '', role: 1 }, { lightId: '', role: 1 }]
    switchName.value = ''
    nameTouched.value = false
    if (!d) return
    const loads = []
    if (!Object.keys(store.storage).length) loads.push(store.setup())
    if (map.unconfigured) loads.push(map.setup())
    await Promise.all(loads)
}, { immediate: true })
</script>

<template>
    <Sheet
        v-model:open="open"
        :title="t('Place switch', 'Colocar interruptor')"
        confirmable
        :can-confirm="canConfirm"
        :busy="busy"
        @confirm="confirm"
    >
        <p class="subheadline secondary intro">
            <span class="mono mac-pill">{{ device?.mac }}</span>
            <span class="intro-line">
                <template v-if="pickedBlindId">
                    {{ t(`Will be set up as ${pickedBlindId} (${store.storage.blinds[pickedBlindId]?.name}).`, `Se configurará como ${pickedBlindId} (${store.storage.blinds[pickedBlindId]?.name}).`) }}
                </template>
                <template v-else-if="isLightMode">
                    {{ t(`ID ${resolvedSwitchId} · Tap the map to change button ${activeSlot + 1}.`, `ID ${resolvedSwitchId} · Toca el plano para asignar el botón ${activeSlot + 1}.`) }}
                </template>
                <template v-else>
                    {{ t('Tap the blind or light it controls on the map.', 'Toca en el plano la persiana o la luz que controla.') }}
                </template>
            </span>
        </p>

        <div class="plan-card">
            <Plan mode="config" :picked="pickedPrimary" :picked-secondary="pickedSecondary" @pick="onPick" />
        </div>

        <div v-if="isLightMode" class="light-setup">
            <Segmented v-model="switchChannels" :options="channelOptions" />

            <!-- Visual Bseed faceplate: tap a button pad to assign it on the map above -->
            <div class="faceplate" :class="{ dual: switchChannels === 2 }">
                <div
                    v-for="idx in (switchChannels === 2 ? [0, 1] : [0])"
                    :key="idx"
                    class="pad"
                    :class="{ selected: activeSlot === idx, empty: !slots[idx].lightId, secondary: idx === 1 }"
                    @click="activeSlot = idx"
                >
                    <div class="pad-top">
                        <span class="pad-num">{{ t(`Button ${idx + 1}`, `Botón ${idx + 1}`) }}</span>
                        <button
                            v-if="idx === 1 && slots[1].lightId"
                            type="button"
                            class="pad-clear"
                            :aria-label="t('Clear button 2', 'Quitar botón 2')"
                            @click.stop="clearSecondSlot"
                        >
                            <X :size="12" :stroke-width="2.6" />
                        </button>
                    </div>
                    <span class="pad-ring"><Lightbulb :size="18" :stroke-width="2" /></span>
                    <span class="pad-name">
                        {{ lightInfo(slots[idx].lightId)?.name || t('Tap map (optional)', 'Toca plano (opcional)') }}
                    </span>
                    <span v-if="slots[idx].lightId" class="pad-role">
                        {{ slots[idx].role === 1 ? t('Primary', 'Principal') : t('Multi-way', 'Conmutada') }}
                    </span>
                </div>
            </div>

            <ListSection
                v-if="currentSlot.lightId"
                :header="switchChannels === 2 ? t(`Button ${activeSlot + 1} mode`, `Modo del botón ${activeSlot + 1}`) : t('Switch mode', 'Modo del interruptor')"
                :footer="roleHelpText"
                class="compact-sec"
            >
                <div class="row seg-row">
                    <Segmented v-model="currentSlot.role" :options="roleOptions" @update:model-value="suggestName" />
                </div>
            </ListSection>

            <ListSection :header="t('Switch name', 'Nombre del interruptor')" class="compact-sec">
                <ListRow :title="t('Name', 'Nombre')">
                    <template #trailing>
                        <input
                            v-model="switchName"
                            class="row-input trailing name-input"
                            type="text"
                            :placeholder="resolvedSwitchId"
                            @input="nameTouched = true"
                        />
                    </template>
                </ListRow>
            </ListSection>
        </div>
    </Sheet>
</template>

<style scoped>
.intro { display: flex; flex-direction: column; align-items: center; gap: 6px; text-align: center; margin-bottom: 14px; }
.mac-pill { padding: 2px 10px; border-radius: 999px; background: var(--fill-3); color: var(--label); font-size: 12.5px; }
.intro-line { font-size: 14px; }
.plan-card { padding: 14px; border-radius: var(--radius-card); background: var(--bg); box-shadow: 0 0 0 0.5px var(--separator); }

.light-setup { display: flex; flex-direction: column; gap: 14px; margin-top: 14px; }

.faceplate {
    display: grid;
    grid-template-columns: 1fr;
    gap: 10px;
}
.faceplate.dual { grid-template-columns: 1fr 1fr; }
.pad {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 6px;
    padding: 12px 12px 14px;
    border-radius: 20px;
    background: var(--cell);
    box-shadow: 0 0 0 0.5px var(--separator);
    cursor: pointer;
    text-align: center;
    transition: box-shadow 0.2s, background 0.2s, transform 0.2s var(--spring);
}
.pad:active { transform: scale(0.98); }
.pad.selected {
    box-shadow: 0 0 0 2px var(--accent);
    background: color-mix(in srgb, var(--accent) 6%, var(--cell));
}
.pad.selected.secondary {
    box-shadow: 0 0 0 2px var(--blue);
    background: color-mix(in srgb, var(--blue) 6%, var(--cell));
}
.pad-top { width: 100%; display: flex; align-items: center; justify-content: space-between; min-height: 18px; }
.pad-num { font-size: 11.5px; font-weight: 700; color: var(--label-2); text-transform: uppercase; letter-spacing: 0.2px; }
.pad-clear { width: 20px; height: 20px; display: grid; place-items: center; border-radius: 50%; background: var(--fill-3); color: var(--label-2); }
.pad-clear:hover { background: var(--red); color: #fff; }
.pad-ring {
    width: 38px;
    height: 38px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: var(--fill-3);
    color: var(--accent);
}
.pad.secondary .pad-ring { color: var(--blue); }
.pad.empty .pad-ring { color: var(--label-3); }
.pad-name { font-size: 14px; font-weight: 600; color: var(--label); line-height: 1.25; }
.pad.empty .pad-name { color: var(--label-3); font-weight: 500; font-size: 13px; }
.pad-role { font-size: 11.5px; font-weight: 600; color: var(--label-2); }

.compact-sec { margin-bottom: 0; }
.seg-row { padding: 10px 14px; }
.seg-row .segmented { width: 100%; }
.name-input { width: 190px; }
</style>
