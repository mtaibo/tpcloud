<script setup>
import AppSidebar from '@ui/AppSidebar.vue'

import { useSections } from '@/config/sections'
import { apiOnline } from '@/config/socket'
import { t } from '@ui/i18n.js'

const { activeSection, homeSections, settingsSections } = useSections()
</script>

<template>
    <AppSidebar>
        <button
            v-for="s in homeSections"
            :key="s.id"
            type="button"
            class="sb-item"
            :class="{ active: activeSection === s.id }"
            @click="activeSection = s.id"
        >
            <component :is="s.icon" :size="18" :stroke-width="1.9" class="sb-icon" />
            <span class="sb-label">{{ s.name }}</span>
        </button>

        <div class="sb-group"><span>{{ t('Settings', 'Ajustes') }}</span></div>
        <button
            v-for="s in settingsSections"
            :key="s.id"
            type="button"
            class="sb-item"
            :class="{ active: activeSection === s.id }"
            @click="activeSection = s.id"
        >
            <component :is="s.icon" :size="18" :stroke-width="1.9" class="sb-icon" />
            <span class="sb-label">{{ s.name }}</span>
        </button>

        <template #footer>
            <p class="status" :class="{ off: !apiOnline }">
                <i />{{ apiOnline ? t('Connected to the house', 'Conectado a la casa') : t('No connection to the house', 'Sin conexión con la casa') }}
            </p>
        </template>
    </AppSidebar>
</template>

<style scoped>
.status { display: flex; align-items: center; gap: 10px; padding: 10px 12px 6px; font-size: 14px; color: var(--label-2); }
.status i { width: 8px; height: 8px; flex-shrink: 0; border-radius: 50%; background: var(--green); }
.status.off i { background: var(--red); }
@media (max-width: 767px) { .status { padding: 0 18px 8px; } .status:not(.off) { display: none; } }
</style>
