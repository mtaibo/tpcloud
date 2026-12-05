<script setup>
import { computed, ref, watch } from 'vue'
import { Lightbulb } from 'lucide-vue-next'

import Sheet from '@ui/Sheet.vue'
import ListSection from '@ui/ListSection.vue'
import ListRow from '@ui/ListRow.vue'
import Plan from '@/components/blueprint/Plan.vue'

import { useBlueprint } from '@/config/blueprint'
import { useDevices } from '@/config/devices'
import { roomForPoint } from '@/config/rooms'
import { t } from '@ui/i18n.js'

// Pick a logical light directly on the floor plan for one button of a switch.
const open = defineModel('open', { type: Boolean, default: false })
const props = defineProps({
    modelValue: { type: String, default: '' },
    switchId:   { type: String, default: '' },
    title:      { type: String, default: '' },
})
const emit = defineEmits(['select'])

const map   = useBlueprint()
const store = useDevices()

const draftId = ref('')

const pickedLight = computed(() => (draftId.value ? store.storage.lights?.[draftId.value] ?? null : null))
const pickedRoom = computed(() => (pickedLight.value ? roomForPoint(pickedLight.value.map, map.storage, draftId.value) : ''))
const pickedMaster = computed(() => {
    const m = pickedLight.value?.master?.switch_id
    if (!m) return null
    return m === props.switchId ? 'self' : m
})

watch(open, async isOpen => {
    if (!isOpen) return
    draftId.value = props.modelValue || ''
    if (map.unconfigured) await map.setup()
})

function confirm() {
    emit('select', draftId.value || '')
    open.value = false
}

function clearLight() {
    emit('select', '')
    open.value = false
}
</script>

<template>
    <Sheet
        v-model:open="open"
        :title="title || t('Select light', 'Seleccionar luz')"
        confirmable
        @confirm="confirm"
    >
        <div class="picked-banner" :class="{ empty: !pickedLight }">
            <span class="picked-icon"><Lightbulb :size="20" :stroke-width="2" /></span>
            <div class="picked-text">
                <template v-if="pickedLight">
                    <span class="headline">{{ pickedLight.name }}</span>
                    <span class="footnote secondary">
                        {{ pickedRoom }} · <span class="mono">{{ draftId }}</span>
                        <template v-if="pickedMaster === 'self'"> · {{ t('this switch', 'este interruptor') }}</template>
                        <template v-else-if="pickedMaster"> · {{ t(`primary: ${pickedMaster}`, `principal: ${pickedMaster}`) }}</template>
                    </span>
                </template>
                <template v-else>
                    <span class="headline">{{ t('No light selected', 'Ninguna luz seleccionada') }}</span>
                    <span class="footnote secondary">{{ t('Tap any light on the floor plan below.', 'Toca cualquier luz en el plano de abajo.') }}</span>
                </template>
            </div>
        </div>

        <div class="plan-card">
            <Plan mode="config" lights-only :picked="draftId || null" @pick="draftId = $event" />
        </div>

        <ListSection v-if="draftId || modelValue" class="clear-sec">
            <ListRow
                :title="t('Remove assigned light', 'Quitar luz asignada')"
                clickable
                destructive
                centered
                @click="clearLight"
            />
        </ListSection>
    </Sheet>
</template>

<style scoped>
.picked-banner {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 12px 14px;
    margin-bottom: 14px;
    border-radius: 20px;
    background: color-mix(in srgb, var(--yellow) 16%, var(--cell));
    box-shadow: 0 0 0 0.5px color-mix(in srgb, var(--yellow) 40%, var(--separator));
    transition: background 0.2s;
}
.picked-banner.empty {
    background: var(--cell);
    box-shadow: 0 0 0 0.5px var(--separator);
}
.picked-icon {
    width: 40px;
    height: 40px;
    flex-shrink: 0;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: linear-gradient(180deg, #ffe066, #ffb800);
    color: #3a2300;
}
.picked-banner.empty .picked-icon {
    background: var(--fill-3);
    color: var(--label-2);
}
.picked-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; }

.plan-card {
    padding: 14px;
    border-radius: var(--radius-card);
    background: var(--bg);
    box-shadow: 0 0 0 0.5px var(--separator);
}
.clear-sec { margin-top: 16px; margin-bottom: 0; }
</style>
