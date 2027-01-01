<script setup>
import { onMounted, ref } from 'vue'

import AlertHost   from '@ui/AlertHost.vue'
import AppBar      from '@ui/AppBar.vue'
import Spinner     from '@ui/Spinner.vue'
import ContextMenu from '@ui/ContextMenu.vue'
import Sidebar     from '@/layout/Sidebar.vue'

import { useDevices }   from '@/config/devices'
import { useBlueprint } from '@/config/blueprint'
import { useSections }  from '@/config/sections'
import { syncBlinds }   from '@/config/blindControl'
import { loadUser, session } from '@/config/user'

const devices = useDevices()
const map = useBlueprint()
const { activeSection, activeComponent } = useSections()
const ready = ref(false)

syncBlinds()

onMounted(async () => {
    try {
        await loadUser()
    } catch {
        window.location.href = `/auth/signin?next=${encodeURIComponent(window.location.pathname)}`
        return
    }
    ready.value = true
    await Promise.all([devices.setup(), map.setup()])
})
</script>

<template>
    <template v-if="ready">
        <AppBar :user="session.user" active="house" wide />
        <div class="panels">
            <Sidebar />
            <main>
                <Transition name="view" mode="out-in">
                    <component :is="activeComponent" :key="activeSection" class="pane" />
                </Transition>
            </main>
        </div>
    </template>
    <div v-else class="splash"><Spinner :size="26" /></div>

    <ContextMenu />
    <AlertHost />
</template>

<style>
html, body, #app { height: 100%; }
/* One screen like the other TPCloud apps: views scroll inside, with no bar and no bounce. */
html, body { overflow: hidden; overscroll-behavior: none; }
* { scrollbar-width: none; user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; }
*::-webkit-scrollbar { display: none; }
input, textarea, .mono { user-select: text; -webkit-user-select: text; }

/* A section: its title and what it has, scrolling inside its panel. */
.view { flex: 1; min-width: 0; overflow-y: auto; overscroll-behavior: none; padding: 24px 28px calc(28px + var(--under-nav)); }
.view .page { max-width: none; margin: 0; padding: 0; }
@media (max-width: 767px) { .view { padding: 10px 16px var(--under-nav); } }
</style>

<style scoped>
.splash { height: 100dvh; display: grid; place-items: center; }
.view-enter-active { transition: opacity 0.22s var(--ease), transform 0.28s var(--ease); }
.view-leave-active { transition: opacity 0.12s ease-in; }
.view-enter-from { opacity: 0; transform: translateY(5px); }
.view-leave-to { opacity: 0; }
</style>
