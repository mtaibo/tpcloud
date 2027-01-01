import { ref } from 'vue'
import { DoorOpen, Home, Lamp, Moon, Power, Sparkles, Sun } from 'lucide-vue-next'

import { api } from './api'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

export const SCENE_ICONS = [
    { key: 'moon',      icon: Moon,     label: () => t('Night', 'Noche') },
    { key: 'sun',       icon: Sun,      label: () => t('Day', 'Día') },
    { key: 'power',     icon: Power,    label: () => t('Power', 'Apagar') },
    { key: 'home',      icon: Home,     label: () => t('Home', 'Casa') },
    { key: 'door-open', icon: DoorOpen, label: () => t('Leave', 'Salir') },
    { key: 'lamp',      icon: Lamp,     label: () => t('Lights', 'Luces') },
    { key: 'sparkles',  icon: Sparkles, label: () => t('Scene', 'Escena') },
]
export const sceneIcon = key => SCENE_ICONS.find(i => i.key === key)?.icon ?? Sparkles

export const runningScene = ref(null)

export async function runScene(sc) {
    if (runningScene.value) return
    runningScene.value = sc.id
    try {
        const res = await api.runScene(sc.id)
        const lockedNote = res.skipped_locked
            ? t(` (${res.skipped_locked} locked, left as they were)`, ` (${res.skipped_locked} bloqueadas, sin tocar)`)
            : ''
        toast(t(`“${sc.name}” done${lockedNote}`, `«${sc.name}», hecho${lockedNote}`))
    } catch (e) {
        console.error('TPHome - Run scene error:', e)
        toast(e.response?.data?.detail ?? t('Couldn’t run the scene', 'No se pudo ejecutar la escena'), 'warning')
    } finally {
        runningScene.value = null
    }
}
