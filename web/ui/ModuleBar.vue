<script setup>
import { defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'

// The bar of an external module's page: the one this server has now, or the copy the module was
// built with (see module.js). It takes what AppBar takes.
const AppBar = defineAsyncComponent(() => import('./AppBar.vue'))
const props = defineProps({
  user: { type: Object, default: null },
  active: { type: String, default: '' },
  wide: { type: Boolean, default: false },
  ownTabs: { type: Boolean, default: false },
  menu: { type: Array, default: () => [] },
})

const SERVED = '/ui/bar.js'
const el = ref(null)
const copy = ref(false)
let bar = null
let gone = false
onMounted(async () => {
  try {
    const { mount } = await import(/* @vite-ignore */ SERVED)
    if (!gone) bar = mount(el.value, { ...props })
  } catch {
    copy.value = true
  }
})
watch(props, now => bar?.update({ ...now }))
onBeforeUnmount(() => { gone = true; bar?.unmount() })
</script>

<template>
  <div class="module-bar">
    <AppBar v-if="copy" v-bind="props" />
    <div v-else ref="el" />
  </div>
</template>
