<script setup>
import { computed, onMounted, ref } from 'vue'
import AlertHost from '@ui/AlertHost.vue'
import AppBar from '@ui/AppBar.vue'
import Icon from '@ui/Icon.vue'
import Landscape from '@ui/Landscape.vue'
import Spinner from '@ui/Spinner.vue'
import { api } from '@ui/api.js'
import { locale, syncLang, t } from '@ui/i18n.js'
import { places } from '@ui/places.js'
import Blinds from './Blinds.vue'
import Questions from './Questions.vue'
import Status from './Status.vue'
import Today from './Today.vue'
import Week from './Week.vue'

const user = ref(null)
const left = ref(null) // tasks for today, once Brain has said
const asked = ref(false) // something waits for an answer: the tasks make room for it
const has = module => user.value?.modules?.includes(module)

const greeting = computed(() => {
  const h = new Date().getHours()
  const part = h < 6 || h >= 21 ? t('Good evening', 'Buenas noches') : h < 13 ? t('Good morning', 'Buenos días') : t('Good afternoon', 'Buenas tardes')
  return `${part}, ${user.value.display_name.split(' ')[0]}`
})
const sentence = computed(() => {
  const day = new Intl.DateTimeFormat(locale(), { weekday: 'long', day: 'numeric', month: 'long' }).format(new Date())
  const words = ['', '', t('Two', 'dos'), t('Three', 'tres'), t('Four', 'cuatro'), t('Five', 'cinco'), t('Six', 'seis'), t('Seven', 'siete'), t('Eight', 'ocho'), t('Nine', 'nueve')]
  const today = t(`It’s ${day}.`, `Es ${day}.`)
  if (left.value === null) return today
  if (left.value === 0) return `${today} ${t('Nothing left to do today.', 'No te queda nada para hoy.')}`
  if (left.value === 1) return `${today} ${t('One thing left to do.', 'Te queda una cosa por hacer.')}`
  const n = words[left.value] || left.value
  return `${today} ${t(`${n} things left to do.`, `Te quedan ${n} cosas por hacer.`)}`
})
// Without Brain there are no tasks nor week: the apps take their place.
const apps = computed(() => places(user.value).filter(p => p.id !== 'home'))

onMounted(async () => {
  window.history.replaceState(null, '', '/')
  const me = await api('/auth/passkey/me')
  syncLang(me)
  user.value = me
})
</script>

<template>
  <div v-if="!user" class="splash"><Spinner :size="26" /></div>
  <template v-else>
    <AppBar :user="user" active="home" />
    <main>
      <section class="hero">
        <Landscape />
        <h1>{{ greeting }}</h1>
        <p>{{ sentence }}</p>
      </section>
      <div class="day">
        <Questions :user="user" @waiting="w => { asked = w }" />
        <Today v-if="has('brain')" :shown="asked ? 4 : 5" @count="n => { left = n }" />
        <nav v-else class="pane block apps">
          <a v-for="p in apps" :key="p.id" :href="p.href"><Icon :name="p.icon" :size="22" fallback="app" />{{ p.name }}</a>
        </nav>
      </div>
      <Blinds v-if="has('home')" class="house" :user="user" />
      <Week v-if="has('brain')" class="week" />
      <Status class="status" :user="user" />
    </main>
    <AlertHost />
  </template>
</template>

<style>
html { overscroll-behavior: none; }
/* A panel of the dashboard: its name, and where to see the rest. */
.block { padding: 18px 22px; }
.block > header { display: flex; align-items: center; gap: 12px; margin-bottom: 10px; }
.block > header h2 { flex: 1; font-size: 20px; font-weight: 600; letter-spacing: -0.015em; }
.block > header > a, .block > header > button { margin: -6px -10px; padding: 6px 10px; border-radius: 999px; font-size: 15px; font-weight: 500; color: var(--accent); }
.block > header > a:hover, .block > header > button:hover { background: var(--fill-3); }
</style>

<style scoped>
.splash { min-height: 100dvh; display: grid; place-items: center; }
/* A mosaic where no two pieces share a size, and all of it fits in the window: the landscape takes
   what the rest leaves. */
main {
  display: grid;
  grid-template: "hero hero day" minmax(226px, 1fr) "week status day" auto "week house house" auto / minmax(0, 1.68fr) minmax(0, 1fr) minmax(0, 1.72fr);
  gap: 14px;
  max-width: 1272px;
  min-height: min(100dvh, 940px);
  margin: 0 auto;
  padding: calc(var(--bar) + 4px) 16px 16px;
}
main:not(:has(> .house)) { grid-template-areas: "hero hero day" "week status day" "week status day"; }
main:not(:has(> .week)) { grid-template-areas: "hero hero day" "status status day" "house house house"; }
main:not(:has(> .week)):not(:has(> .house)) { grid-template-areas: "hero hero day" "status status day" "status status day"; }
.day { grid-area: day; display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.day > :last-child { flex: 1; }
.house { grid-area: house; }
.week { grid-area: week; }
.status { grid-area: status; }
.hero { grid-area: hero; position: relative; isolation: isolate; display: flex; flex-direction: column; justify-content: flex-end; padding: 22px 26px; border-radius: var(--radius-card); overflow: hidden; color: #fff; }
.hero svg { position: absolute; inset: 0; z-index: -2; width: 100%; height: 100%; }
.hero::before { content: ""; position: absolute; inset: 0; z-index: -1; background: linear-gradient(transparent 40%, rgba(8, 10, 16, 0.6)); }
.hero h1 { font-size: clamp(34px, 3.6vw, 46px); line-height: 1.02; font-weight: 600; letter-spacing: -0.035em; text-wrap: balance; }
.hero p { margin-top: 8px; font-size: 17px; color: rgba(255, 255, 255, 0.92); text-wrap: pretty; }
.apps { display: flex; flex-direction: column; gap: 2px; }
.apps a { display: flex; align-items: center; gap: 14px; margin: 0 -10px; padding: 11px 10px; border-radius: 12px; font-weight: 500; }
.apps a:hover { background: var(--fill-4); }
.apps .icon { color: var(--accent); }

@media (max-width: 1099px) {
  main { grid-template: "hero day" minmax(226px, 1fr) "week day" auto "week house" auto "status status" auto / minmax(0, 1.2fr) minmax(0, 1fr) !important; }
}
@media (max-width: 767px) {
  main { display: flex; flex-direction: column; gap: 12px; padding: calc(72px + env(safe-area-inset-top)) 12px calc(100px + env(safe-area-inset-bottom)); }
  .day { gap: 12px; }
  .hero { min-height: 220px; padding: 20px; }
}
</style>
<style>@media (max-width: 767px) { .block { padding: 18px; } }</style>
