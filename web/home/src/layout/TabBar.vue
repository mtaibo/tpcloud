<script setup>
import { computed } from 'vue'
import TabBar from '@ui/TabBar.vue'
import { useSections } from '@/config/sections'

const { activeSection, allSections } = useSections()
const items = computed(() => allSections.map(s => ({ id: s.id, label: s.name, icon: s.icon })))
</script>

<template>
    <TabBar :items="items" :active="activeSection" @select="activeSection = $event" />
</template>
