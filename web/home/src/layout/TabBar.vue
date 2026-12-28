<script setup>
import { computed } from 'vue'
import TabBar from '@ui/TabBar.vue'
import { t } from '@ui/i18n.js'
import { useSections } from '@/config/sections'
import { session, signOut } from '@/config/user'

const { activeSection, homeSections, settingsSections } = useSections()
const asTab = s => ({ id: s.id, label: s.name, icon: s.icon })
const items = computed(() => homeSections.map(asTab))
const more = computed(() => [{ header: t('Settings', 'Ajustes'), items: settingsSections.map(asTab) }])
</script>

<template>
    <TabBar :items="items" :more="more" :active="activeSection" :user="session.user" :on-sign-out="signOut" @select="activeSection = $event" />
</template>
