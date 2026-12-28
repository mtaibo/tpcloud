<script setup>
import { computed, ref } from 'vue'
import {
    Blinds, DoorOpen, Home, Lamp, Lightbulb, Moon, Play, Plus, Power,
    Sparkles, Sun, Trash2,
} from 'lucide-vue-next'

import ListSection from '@ui/ListSection.vue'
import ListRow from '@ui/ListRow.vue'
import Sheet from '@ui/Sheet.vue'
import Segmented from '@ui/Segmented.vue'
import Spinner from '@ui/Spinner.vue'
import LightPickerSheet from '@/layout/settings/LightPickerSheet.vue'

import { useDevices } from '@/config/devices'
import { api } from '@/config/api'
import { session } from '@/config/user'
import { ask, toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

const store = useDevices()
const isAdmin = computed(() => session.user?.is_admin === true)

const ICONS = [
    { key: 'moon',      icon: Moon,     label: () => t('Night', 'Noche') },
    { key: 'sun',       icon: Sun,      label: () => t('Day', 'Día') },
    { key: 'power',     icon: Power,    label: () => t('Power', 'Apagar') },
    { key: 'home',      icon: Home,     label: () => t('Home', 'Casa') },
    { key: 'door-open', icon: DoorOpen, label: () => t('Leave', 'Salir') },
    { key: 'lamp',      icon: Lamp,     label: () => t('Lights', 'Luces') },
    { key: 'sparkles',  icon: Sparkles, label: () => t('Scene', 'Escena') },
]

const iconMap = Object.fromEntries(ICONS.map(i => [i.key, i.icon]))
const sceneIcon = key => iconMap[key] ?? Sparkles

const runningId = ref(null)
const editorOpen = ref(false)
const editingId = ref(null)
const saving = ref(false)
const draftName = ref('')
const draftIcon = ref('moon')
const draftActions = ref([])

const pickerOpen = ref(false)
const pickerActionIdx = ref(-1)

const allLights = computed(() =>
    Object.entries(store.storage.lights ?? {}).map(([id, d]) => ({ id, name: d.name }))
)
const allBlinds = computed(() =>
    Object.entries(store.storage.blinds ?? {}).map(([id, d]) => ({ id, name: d.name }))
)

const lightOpOptions = computed(() => [
    { value: 'off',    label: t('Off', 'Apagar') },
    { value: 'on',     label: t('On', 'Encender') },
    { value: 'toggle', label: t('Toggle', 'Alternar') },
])

const blindOpOptions = computed(() => [
    { value: 'up',   label: t('Open', 'Subir') },
    { value: 'down', label: t('Close', 'Bajar') },
    { value: 'stop', label: t('Stop', 'Parar') },
    { value: 'set',  label: t('Position', 'Posición') },
])

function lightName(id) {
    return store.storage.lights?.[id]?.name ?? id
}

function blindName(id) {
    return store.storage.blinds?.[id]?.name ?? id
}

function describeAction(a) {
    if (a.kind === 'all_lights') {
        if (a.op === 'off') return t('All lights off', 'Apagar todas las luces')
        if (a.op === 'on') return t('All lights on', 'Encender todas las luces')
        return t('Toggle all lights', 'Alternar todas las luces')
    }
    if (a.kind === 'light') {
        const verb = a.op === 'on' ? t('Turn on', 'Encender') : a.op === 'off' ? t('Turn off', 'Apagar') : t('Toggle', 'Alternar')
        return `${verb} ${lightName(a.id)}`
    }
    if (a.kind === 'blind') {
        if (a.op === 'set') return `${blindName(a.id)} → ${a.value ?? 0}%`
        const verb = a.op === 'up' ? t('Open', 'Subir') : a.op === 'down' ? t('Close', 'Bajar') : t('Stop', 'Parar')
        return `${verb} ${blindName(a.id)}`
    }
    return ''
}

function sceneSubtitle(sc) {
    const parts = [`#${sc.id}`]
    const steps = (sc.actions ?? []).map(describeAction).filter(Boolean)
    if (steps.length) parts.push(steps.slice(0, 3).join(' · ') + (steps.length > 3 ? ` (+${steps.length - 3})` : ''))
    if (sc.bindings?.length) {
        const btns = sc.bindings.map(b => `${b.switch_id} B${b.channel + 1}`).join(', ')
        parts.push(t(`2 s hold: ${btns}`, `Mantener 2 s: ${btns}`))
    }
    return parts.join(' · ')
}

async function runScene(sc) {
    if (runningId.value) return
    runningId.value = sc.id
    try {
        const res = await api.runScene(sc.id)
        const lockedNote = res.skipped_locked
            ? t(` (${res.skipped_locked} locked skipped)`, ` (${res.skipped_locked} bloqueadas omitidas)`)
            : ''
        toast(t(`“${sc.name}” executed${lockedNote}`, `«${sc.name}» ejecutada${lockedNote}`))
    } catch (e) {
        console.error('TPHome - Run scene error:', e)
        toast(e.response?.data?.detail ?? t('Couldn’t run the scene', 'No se pudo ejecutar la escena'), 'warning')
    } finally {
        runningId.value = null
    }
}

function openCreate() {
    editingId.value = null
    draftName.value = ''
    draftIcon.value = 'moon'
    draftActions.value = [{ kind: 'all_lights', op: 'off' }]
    editorOpen.value = true
}

function openEdit(sc) {
    if (!isAdmin.value) return
    editingId.value = sc.id
    draftName.value = sc.name
    draftIcon.value = sc.icon || 'sparkles'
    draftActions.value = (sc.actions ?? []).map(a => ({ ...a }))
    editorOpen.value = true
}

function addAllLights() {
    draftActions.value.push({ kind: 'all_lights', op: 'off' })
}

function addLight() {
    const first = allLights.value[0]?.id ?? ''
    draftActions.value.push({ kind: 'light', id: first, op: 'off' })
    pickerActionIdx.value = draftActions.value.length - 1
    pickerOpen.value = true
}

function addBlind() {
    const first = allBlinds.value[0]?.id ?? ''
    if (!first) {
        toast(t('No blinds configured', 'No hay persianas configuradas'), 'warning')
        return
    }
    draftActions.value.push({ kind: 'blind', id: first, op: 'down', value: 0 })
}

function removeAction(idx) {
    draftActions.value.splice(idx, 1)
}

function openLightPicker(idx) {
    pickerActionIdx.value = idx
    pickerOpen.value = true
}

function onLightPicked(lightId) {
    if (pickerActionIdx.value < 0 || !draftActions.value[pickerActionIdx.value]) return
    if (!lightId) {
        draftActions.value.splice(pickerActionIdx.value, 1)
    } else {
        draftActions.value[pickerActionIdx.value].id = lightId
    }
    pickerActionIdx.value = -1
}

const canSave = computed(() =>
    draftName.value.trim().length > 0 &&
    draftActions.value.length > 0 &&
    draftActions.value.every(a => a.kind === 'all_lights' || !!a.id)
)

async function saveScene() {
    if (!canSave.value || saving.value) return
    saving.value = true
    try {
        const payload = {
            name: draftName.value.trim(),
            icon: draftIcon.value,
            actions: draftActions.value.map(a => {
                if (a.kind === 'all_lights') return { kind: 'all_lights', op: a.op }
                if (a.kind === 'light') return { kind: 'light', id: a.id, op: a.op }
                return a.op === 'set'
                    ? { kind: 'blind', id: a.id, op: 'set', value: Math.max(0, Math.min(100, Number(a.value ?? 0))) }
                    : { kind: 'blind', id: a.id, op: a.op }
            }),
        }
        if (editingId.value) {
            await api.updateScene(editingId.value, payload)
            toast(t('Scene saved', 'Escena guardada'))
        } else {
            await api.createScene(payload)
            toast(t('Scene created', 'Escena creada'))
        }
        editorOpen.value = false
        await store.loadScenes()
    } catch (e) {
        console.error('TPHome - Save scene error:', e)
        toast(e.response?.data?.detail ?? t('Couldn’t save the scene', 'No se pudo guardar la escena'), 'warning')
    } finally {
        saving.value = false
    }
}

async function deleteEditingScene() {
    if (!editingId.value) return
    const ok = await ask({
        title: t(`Delete “${draftName.value}”?`, `¿Eliminar «${draftName.value}»?`),
        message: t(
            'Any switch button assigned to this scene will be cleared automatically.',
            'Cualquier botón de interruptor que tuviera esta escena asignada quedará sin escena.'
        ),
        actions: [
            { label: t('Cancel', 'Cancelar'), role: 'cancel', value: false },
            { label: t('Delete', 'Eliminar'), role: 'destructive', value: true },
        ],
    })
    if (!ok) return
    saving.value = true
    try {
        await api.deleteScene(editingId.value)
        editorOpen.value = false
        await Promise.all([store.loadScenes(), store.update()])
        toast(t('Scene deleted', 'Escena eliminada'))
    } catch (e) {
        console.error('TPHome - Delete scene error:', e)
        toast(e.response?.data?.detail ?? t('Couldn’t delete the scene', 'No se pudo eliminar la escena'), 'warning')
    } finally {
        saving.value = false
    }
}
</script>

<template>
    <div class="view">
        <div class="page">
            <header class="page-header row-header">
                <h1 class="large-title">{{ t('Scenes', 'Escenas') }}</h1>
                <button v-if="isAdmin" type="button" class="btn btn-prominent new-btn" @click="openCreate">
                    <Plus :size="17" :stroke-width="2.4" />
                    <span>{{ t('New scene', 'Nueva escena') }}</span>
                </button>
            </header>

            <div v-if="!store.scenes.length" class="empty">
                <Sparkles :size="44" :stroke-width="1.5" class="empty-icon" />
                <h3>{{ t('No scenes yet', 'Sin escenas todavía') }}</h3>
                <p class="subheadline">
                    {{ t(
                        'Create a scene to control several lights or blinds at once — and optionally trigger it by holding any switch button for 2 seconds.',
                        'Crea una escena para controlar varias luces o persianas a la vez, y asígnala opcionalmente a mantener pulsado 2 segundos cualquier botón.'
                    ) }}
                </p>
            </div>

            <ListSection
                v-else
                :header="t('Your scenes', 'Tus escenas')"
                :footer="t('Assign any scene to a physical button in Devices → Button settings → Hold 2 s.', 'Asigna cualquier escena a un botón físico en Dispositivos → Ajustes del botón → Mantener 2 s.')"
            >
                <ListRow
                    v-for="sc in store.scenes"
                    :key="sc.id"
                    :title="sc.name"
                    :subtitle="sceneSubtitle(sc)"
                    small-subtitle
                    :clickable="isAdmin"
                    :chevron="isAdmin"
                    @click="openEdit(sc)"
                >
                    <template #leading>
                        <span class="row-icon" style="background: var(--accent)">
                            <component :is="sceneIcon(sc.icon)" :size="18" :stroke-width="2" />
                        </span>
                    </template>
                    <template #trailing>
                        <button
                            type="button"
                            class="run-btn"
                            :disabled="runningId === sc.id"
                            :aria-label="t('Run scene', 'Ejecutar escena')"
                            @click.stop="runScene(sc)"
                        >
                            <Spinner v-if="runningId === sc.id" :size="14" style="color: #fff" />
                            <Play v-else :size="14" :stroke-width="2.4" />
                            <span>{{ t('Run', 'Ejecutar') }}</span>
                        </button>
                    </template>
                </ListRow>
            </ListSection>
        </div>

        <Sheet
            v-model:open="editorOpen"
            :title="editingId ? t(`Edit scene #${editingId}`, `Editar escena #${editingId}`) : t('New scene', 'Nueva escena')"
            confirmable
            :can-confirm="canSave"
            :busy="saving"
            @confirm="saveScene"
        >
            <ListSection :header="t('Details', 'Detalles')" class="compact-sec">
                <ListRow :title="t('Name', 'Nombre')">
                    <template #trailing>
                        <input
                            v-model="draftName"
                            class="row-input trailing name-input"
                            type="text"
                            :placeholder="t('Good night', 'Buenas noches')"
                        />
                    </template>
                </ListRow>
                <div class="row icon-picker">
                    <button
                        v-for="item in ICONS"
                        :key="item.key"
                        type="button"
                        class="icon-chip"
                        :class="{ on: draftIcon === item.key }"
                        :title="item.label()"
                        @click="draftIcon = item.key"
                    >
                        <component :is="item.icon" :size="18" :stroke-width="2" />
                    </button>
                </div>
            </ListSection>

            <ListSection :header="t('Actions', 'Acciones')" class="compact-sec">
                <div v-for="(act, idx) in draftActions" :key="idx" class="action-card">
                    <div class="action-head">
                        <span class="action-title">
                            <template v-if="act.kind === 'all_lights'">
                                <Power :size="15" :stroke-width="2.2" />
                                {{ t('All lights', 'Todas las luces') }}
                            </template>
                            <template v-else-if="act.kind === 'light'">
                                <Lightbulb :size="15" :stroke-width="2.2" />
                                <button type="button" class="link-btn" @click="openLightPicker(idx)">
                                    {{ act.id ? lightName(act.id) : t('Pick light…', 'Elegir luz…') }}
                                </button>
                            </template>
                            <template v-else>
                                <Blinds :size="15" :stroke-width="2.2" />
                                <select v-model="act.id" class="inline-select">
                                    <option v-for="b in allBlinds" :key="b.id" :value="b.id">{{ b.name }}</option>
                                </select>
                            </template>
                        </span>
                        <button type="button" class="remove-btn" @click="removeAction(idx)">
                            <Trash2 :size="14" :stroke-width="2.2" />
                        </button>
                    </div>

                    <Segmented
                        v-if="act.kind === 'all_lights' || act.kind === 'light'"
                        v-model="act.op"
                        :options="lightOpOptions"
                    />
                    <template v-else>
                        <Segmented v-model="act.op" :options="blindOpOptions" />
                        <div v-if="act.op === 'set'" class="pos-row">
                            <span class="footnote secondary">{{ t('Position', 'Posición') }}: {{ act.value ?? 0 }}%</span>
                            <input v-model.number="act.value" type="range" min="0" max="100" step="5" />
                        </div>
                    </template>
                </div>

                <div class="row add-row">
                    <button type="button" class="add-pill" @click="addLight">
                        <Lightbulb :size="14" :stroke-width="2.2" /> {{ t('+ Light', '+ Luz') }}
                    </button>
                    <button type="button" class="add-pill" @click="addAllLights">
                        <Power :size="14" :stroke-width="2.2" /> {{ t('+ All lights', '+ Todas las luces') }}
                    </button>
                    <button v-if="allBlinds.length" type="button" class="add-pill" @click="addBlind">
                        <Blinds :size="14" :stroke-width="2.2" /> {{ t('+ Blind', '+ Persiana') }}
                    </button>
                </div>
            </ListSection>

            <ListSection v-if="editingId" class="compact-sec">
                <ListRow
                    :title="t('Delete scene', 'Eliminar escena')"
                    clickable
                    destructive
                    centered
                    @click="deleteEditingScene"
                />
            </ListSection>
        </Sheet>

        <LightPickerSheet
            v-model:open="pickerOpen"
            :model-value="pickerActionIdx >= 0 ? (draftActions[pickerActionIdx]?.id || '') : ''"
            :title="t('Pick light for scene', 'Elegir luz para la escena')"
            @select="onLightPicked"
        />
    </div>
</template>

<style scoped>
.row-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.new-btn { display: inline-flex; align-items: center; gap: 6px; height: 38px; padding: 0 14px; border-radius: 999px; font-size: 14px; font-weight: 600; }
.run-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 32px;
    padding: 0 12px;
    border-radius: 999px;
    background: var(--accent);
    color: #fff;
    font-size: 13px;
    font-weight: 600;
}
.run-btn:disabled { opacity: 0.6; }

.compact-sec { margin-bottom: 14px; }
.name-input { width: 200px; }
.icon-picker { display: flex; flex-wrap: wrap; gap: 8px; padding: 10px 14px; }
.icon-chip {
    width: 38px;
    height: 38px;
    border-radius: 12px;
    display: grid;
    place-items: center;
    background: var(--fill-3);
    color: var(--label-2);
}
.icon-chip.on { background: var(--accent); color: #fff; }

.action-card {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 12px 14px;
    border-bottom: 0.5px solid var(--separator);
}
.action-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.action-title { display: inline-flex; align-items: center; gap: 7px; font-size: 14px; font-weight: 600; color: var(--label); }
.link-btn { color: var(--accent); font-weight: 600; font-size: 14px; }
.inline-select {
    padding: 4px 8px;
    border-radius: 8px;
    border: 0.5px solid var(--separator);
    background: var(--fill-4);
    color: var(--label);
    font-size: 13.5px;
}
.remove-btn {
    width: 28px;
    height: 28px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: var(--fill-3);
    color: var(--label-2);
}
.remove-btn:hover { background: var(--red); color: #fff; }
.pos-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.pos-row input[type="range"] { flex: 1; }

.add-row { display: flex; flex-wrap: wrap; gap: 8px; padding: 12px 14px; }
.add-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 32px;
    padding: 0 12px;
    border-radius: 999px;
    background: var(--fill-3);
    color: var(--label);
    font-size: 13px;
    font-weight: 600;
}
.add-pill:hover { background: var(--fill-2); }

@media (max-width: 767px) {
    .run-btn { width: 40px; height: 40px; padding: 0; justify-content: center; }
    .run-btn > span:not(.spinner) { display: none; }
    .icon-picker { display: grid; grid-template-columns: repeat(7, 1fr); gap: 6px; }
    .icon-chip { width: auto; height: 42px; }
    .remove-btn { width: 36px; height: 36px; }
    .add-pill { height: 38px; }
}
@media (max-width: 360px) { .new-btn span { display: none; } }
</style>
