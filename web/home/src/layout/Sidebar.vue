<script setup>
import { House } from 'lucide-vue-next'
import AppSidebar from '@ui/AppSidebar.vue'

import { useSections } from '@/config/sections'
import { apiOnline } from '@/config/socket'
import { session, signOut } from '@/config/user'
import { t } from '@ui/i18n.js'

const { activeSection, homeSections, settingsSections } = useSections()
</script>

<template>
    <AppSidebar
        :title="t('Home', 'Casa')"
        brand-gradient="linear-gradient(180deg, #ffb340, #ff9500)"
        :user="session.user"
        :on-sign-out="signOut"
    >
        <template #brand-icon><House :size="15" :stroke-width="2.4" /></template>

        <div class="sb-group"><span>{{ t('Home', 'Casa') }}</span></div>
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

        <div class="sb-group"><span>{{ t('Settings', 'Configuración') }}</span></div>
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
.status { display: flex; align-items: center; gap: 8px; padding: 10px 10px 8px; border-top: 0.5px solid var(--separator); font-size: 11.5px; color: var(--label-2); }
.status i { width: 7px; height: 7px; flex-shrink: 0; border-radius: 50%; background: var(--green); box-shadow: 0 0 6px var(--green); }
.status.off i { background: var(--red); box-shadow: none; }
</style>
