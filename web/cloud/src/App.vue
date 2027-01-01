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
      <div class="pair">
        <section class="hero">
          <Landscape />
          <h1>{{ greeting }}</h1>
          <p>{{ sentence }}</p>
        </section>
        <div class="day">
          <Questions :user="user" />
          <Today v-if="has('brain')" @count="n => { left = n }" />
          <nav v-else class="pane block apps">
            <a v-for="p in apps" :key="p.id" :href="p.href"><Icon :name="p.icon" :size="22" fallback="app" />{{ p.name }}</a>
          </nav>
        </div>
      </div>
      <div class="pair flip">
        <Blinds v-if="has('home')" :user="user" />
        <Week v-if="has('brain')" />
      </div>
      <Status :user="user" />
    </main>
    <AlertHost />
  </template>
</template>

<style>
html { overscroll-behavior: none; }
/* A panel of the dashboard: its name, and where to see the rest. */
.block { padding: 22px 24px; }
.block > header { display: flex; align-items: center; gap: 12px; margin-bottom: 14px; }
.block > header h2 { flex: 1; font-size: 21px; font-weight: 600; letter-spacing: -0.015em; }
.block > header > a, .block > header > button { margin: -6px -10px; padding: 6px 10px; border-radius: 999px; font-size: 15px; font-weight: 500; color: var(--accent); }
.block > header > a:hover, .block > header > button:hover { background: var(--fill-3); }
</style>

<style scoped>
.splash { min-height: 100dvh; display: grid; place-items: center; }
main { display: flex; flex-direction: column; gap: 16px; max-width: 1272px; margin: 0 auto; padding: calc(var(--bar) + 4px) 16px 40px; }
.pair { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr); gap: 16px; }
.pair.flip { grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); }
.pair:empty { display: none; }
.day { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.day > :last-child { flex: 1; }
.hero { position: relative; isolation: isolate; display: flex; flex-direction: column; justify-content: flex-end; min-height: 430px; padding: 30px 32px; border-radius: var(--radius-card); overflow: hidden; color: #fff; }
.hero svg { position: absolute; inset: 0; z-index: -2; width: 100%; height: 100%; }
.hero::before { content: ""; position: absolute; inset: 0; z-index: -1; background: linear-gradient(transparent 40%, rgba(8, 10, 16, 0.6)); }
.hero h1 { font-size: clamp(36px, 4.6vw, 60px); line-height: 1.02; font-weight: 600; letter-spacing: -0.035em; text-wrap: balance; }
.hero p { max-width: 44ch; margin-top: 10px; font-size: 18px; color: rgba(255, 255, 255, 0.92); text-wrap: pretty; }
.apps { display: flex; flex-direction: column; gap: 2px; }
.apps a { display: flex; align-items: center; gap: 14px; margin: 0 -10px; padding: 11px 10px; border-radius: 12px; font-weight: 500; }
.apps a:hover { background: var(--fill-4); }
.apps .icon { color: var(--accent); }

@media (max-width: 1020px) { .pair { grid-template-columns: minmax(0, 1fr); } .hero { min-height: 360px; } }
@media (max-width: 767px) {
  main { gap: 12px; padding: calc(72px + env(safe-area-inset-top)) 12px calc(100px + env(safe-area-inset-bottom)); }
  .pair, .day { gap: 12px; }
  .pair.flip { grid-template-columns: minmax(0, 1fr); }
  .hero { min-height: 320px; padding: 22px; }
  .hero p { font-size: 17px; }
}
</style>
<style>@media (max-width: 767px) { .block { padding: 18px; } }</style>
