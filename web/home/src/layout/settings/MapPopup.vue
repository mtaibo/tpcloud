<script setup>
import { computed, ref, watch } from 'vue'

import Sheet from '@ui/Sheet.vue'
import Plan from '@/components/blueprint/Plan.vue'

import { useBlueprint } from '@/config/blueprint'
import { useDevices } from '@/config/devices'
import { api } from '@/config/api'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

// Placing a new switch: tap a blind or light on the plan.
// For lights, choose 1G/2G and Master vs Satellite (multi-way conmutada).
const props = defineProps({ device: { type: Object, default: null } })
const emit = defineEmits(['done', 'cancel'])

const map   = useBlueprint()
const store = useDevices()

const pickedId       = ref(null)
const switchChannels = ref(1)
const switchRole     = ref(1) // 1=MASTER, 2=SATELLITE
const switchName     = ref('')
const secondLightId  = ref('')
const busy           = ref(false)

const open = computed({
    get: () => !!props.device,
    set: v => { if (!v) emit('cancel') },
})

const categoryOf = id => ['blinds', 'lights'].find(cat => id in (store.storage[cat] ?? {}))
const picked = computed(() => {
    const category = pickedId.value && categoryOf(pickedId.value)
    return category ? { id: pickedId.value, name: store.storage[category][pickedId.value]?.name, category } : null
})

const allLights = computed(() =>
    Object.entries(store.storage.lights ?? {}).map(([id, d]) => ({ id, name: d.name }))
)

// Suggest next free Szzdd physical switch ID in the tapped light's zone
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
    if (!picked.value) return null
    if (picked.value.category === 'blinds') return picked.value.id
    // Use Lzzdd if 1G Master and that ID isn't taken; otherwise assign a physical Szzdd ID
    const alreadyTaken = picked.value.id in (store.storage.switches ?? {})
    if (switchChannels.value === 1 && switchRole.value === 1 && !alreadyTaken) {
        return picked.value.id
    }
    return nextSwitchId(picked.value.id)
})

watch(pickedId, id => {
    if (!id) return
    const cat = categoryOf(id)
    if (cat === 'lights') {
        const light = store.storage.lights[id]
        // Auto-suggest Satellite if this light already has a Master switch!
        switchRole.value = light?.master ? 2 : 1
        switchName.value = light?.master
            ? `${light.name} (${t('2nd switch', 'conmutada')})`
            : (light?.name ?? id)
    }
})

async function confirm() {
    if (!picked.value) return
    busy.value = true
    try {
        if (picked.value.category === 'blinds') {
            await api.configurePending(
                props.device.mac,
                picked.value.id,
                store.storage.blinds[picked.value.id].prefs
            )
            toast(t(`${props.device.mac} is now ${picked.value.name}`, `${props.device.mac} es ahora ${picked.value.name}`))
        } else {
            const swId = resolvedSwitchId.value
            const bindings = [{
                channel:   0,
                name:      picked.value.name,
                light_id:  picked.value.id,
                role:      switchRole.value,
                relay_idx: switchRole.value === 1 ? 0 : 255,
                power_on:  2,
                locked:    false,
            }]
            if (switchChannels.value === 2) {
                const l2 = secondLightId.value || null
                const l2HasMaster = l2 && !!store.storage.lights?.[l2]?.master
                const role2 = l2 ? (l2HasMaster ? 2 : 1) : 0
                bindings.push({
                    channel:   1,
                    name:      l2 ? (store.storage.lights?.[l2]?.name ?? '') : '',
                    light_id:  l2,
                    role:      role2,
                    relay_idx: role2 === 1 ? 1 : 255,
                    power_on:  2,
                    locked:    false,
                })
            }
            await api.configurePending(props.device.mac, swId, {}, {
                name:     switchName.value || picked.value.name,
                channels: switchChannels.value,
                bindings,
            })
            toast(t(`${props.device.mac} is now ${switchName.value || swId}`, `${props.device.mac} es ahora ${switchName.value || swId}`))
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
    pickedId.value = null
    switchChannels.value = 1
    switchRole.value = 1
    switchName.value = ''
    secondLightId.value = ''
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
        :can-confirm="!!picked"
        :busy="busy"
        @confirm="confirm"
    >
        <p class="subheadline secondary intro">
            <span class="mono">{{ device?.mac }}</span><br />
            <template v-if="picked">
                {{ t(`Will be set up as ${resolvedSwitchId} (${picked.name}).`, `Se configurará como ${resolvedSwitchId} (${picked.name}).`) }}
            </template>
            <template v-else>
                {{ t('Tap the blind or light it controls on the map.', 'Toca en el plano la persiana o la luz que controla.') }}
            </template>
        </p>

        <div class="plan-card">
            <Plan mode="config" :picked="pickedId" @pick="pickedId = $event" />
        </div>

        <div v-if="picked?.category === 'lights'" class="light-opts">
            <label class="opt">
                <span>{{ t('Name', 'Nombre') }}</span>
                <input v-model="switchName" type="text" />
            </label>
            <div class="opt-row">
                <label class="opt">
                    <span>{{ t('Buttons', 'Botones') }}</span>
                    <select v-model.number="switchChannels">
                        <option :value="1">{{ t('1 button (1G)', '1 botón (1G)') }}</option>
                        <option :value="2">{{ t('2 buttons (2G)', '2 botones (2G)') }}</option>
                    </select>
                </label>
                <label class="opt">
                    <span>{{ t('Button 1 role', 'Rol botón 1') }}</span>
                    <select v-model.number="switchRole">
                        <option :value="1">{{ t('Master (load)', 'Maestro (carga)') }}</option>
                        <option :value="2">{{ t('Satellite (multi-way)', 'Satélite (conmutada)') }}</option>
                    </select>
                </label>
            </div>
            <label v-if="switchChannels === 2" class="opt">
                <span>{{ t('Button 2 light (optional)', 'Luz del botón 2 (opcional)') }}</span>
                <select v-model="secondLightId">
                    <option value="">{{ t('Configure later', 'Configurar después') }}</option>
                    <option v-for="l in allLights" :key="l.id" :value="l.id">
                        {{ l.name }} ({{ l.id }})
                    </option>
                </select>
            </label>
        </div>
    </Sheet>
</template>

<style scoped>
.intro { text-align: center; margin-bottom: 16px; }
.plan-card { padding: 16px; border-radius: var(--radius-card); background: var(--bg); }
.light-opts { display: flex; flex-direction: column; gap: 10px; margin-top: 14px; }
.opt-row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.opt { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--label-2); }
.opt input, .opt select {
    padding: 8px 10px;
    border-radius: 10px;
    border: none;
    background: var(--fill-3);
    color: var(--label);
    font-size: 14px;
}
</style>
