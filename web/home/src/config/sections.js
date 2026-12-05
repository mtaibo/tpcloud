import { ref, computed, markRaw } from 'vue'
import { Blinds, Cpu, HardDriveDownload, Lightbulb, Map, Sparkles } from 'lucide-vue-next'

import Blueprint       from '@/layout/dashboard/Blueprint.vue'
import BlindsSection   from '@/layout/dashboard/BlindsSection.vue'
import LightsSection   from '@/layout/dashboard/LightsSection.vue'
import ScenesSection   from '@/layout/dashboard/ScenesSection.vue'
import Devices         from '@/layout/settings/Devices.vue'
import FirmwareManager from '@/layout/settings/FirmwareManager.vue'
import { t } from '@ui/i18n.js'

// What the sidebar (and the phone's tab bar) can open.
export const homeSections = [
    { id: 'blueprint', get name() { return t('Map', 'Plano') },     icon: markRaw(Map),       component: markRaw(Blueprint) },
    { id: 'blinds',    get name() { return t('Blinds', 'Persianas') }, icon: markRaw(Blinds), component: markRaw(BlindsSection) },
    { id: 'lights',    get name() { return t('Lights', 'Luces') },  icon: markRaw(Lightbulb), component: markRaw(LightsSection) },
    { id: 'scenes',    get name() { return t('Scenes', 'Escenas') }, icon: markRaw(Sparkles), component: markRaw(ScenesSection) },
]

export const settingsSections = [
    { id: 'devices', get name() { return t('Devices', 'Dispositivos') }, icon: markRaw(Cpu),               component: markRaw(Devices) },
    { id: 'firmware', name: 'Firmware',     icon: markRaw(HardDriveDownload), component: markRaw(FirmwareManager) },
]

export const allSections = [...homeSections, ...settingsSections]

const activeSection = ref(homeSections[0].id)
export const pendingDeviceId = ref(null)

// Opens a device's settings from anywhere (a blind's sheet, a light tile, the plan…).
export function navigateToDevice(deviceId) {
    pendingDeviceId.value = deviceId
    activeSection.value = 'devices'
}

export function useSections() {
    const activeComponent = computed(() => allSections.find(s => s.id === activeSection.value)?.component ?? null)
    return { homeSections, settingsSections, allSections, activeSection, activeComponent }
}
