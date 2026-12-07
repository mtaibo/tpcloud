<script setup>
import { computed, onMounted, ref } from 'vue'
import { isFolderNote } from '../paths.js'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import { t } from '@ui/i18n.js'

import { get } from '../api.js'
import { render } from '../markdown.js'
import { plain } from '../plain.js'
import { go, openNote } from '../router.js'
import { state } from '../state.js'

// You, as the brain knows you: your profile, your topics and how your views moved, the journal
// of saved sessions, and the timeline of everything you've built.
const tree = ref(null)
const profile = ref(null)
const timeline = ref(null)

const me = computed(() => (tree.value || []).filter(n => n.path.startsWith('me/')))
const topics = computed(() => (tree.value || []).filter(n => (/^topics\/[^/]+\/[^/]+\.md$/.test(n.path) && isFolderNote(n.path))))
const sessions = computed(() => (tree.value || []).filter(n => n.type === 'session').sort((a, b) => (b.updated || '').localeCompare(a.updated || '')).slice(0, 12))
const journal = computed(() => (tree.value || []).filter(n => n.path.startsWith('journal/') && n.path !== 'journal/journal.md').sort((a, b) => b.path.localeCompare(a.path)).slice(0, 8))
const months = computed(() => {
  const text = timeline.value?.body || ''
  const out = []
  for (const m of text.matchAll(/^### (\d{4}-\d{2}) \((\d+) commits\)/gm)) out.push({ month: m[1], n: Number(m[2]) })
  return out
})
const maxMonth = computed(() => Math.max(1, ...months.value.map(m => m.n)))

onMounted(async () => {
  tree.value = await get('/tree')
  for (const p of ['me/profile.md', 'me/me.md']) {
    try { profile.value = await get(`/note?path=${encodeURIComponent(p)}`); break } catch { /* not there yet */ }
  }
  try { timeline.value = await get('/note?path=projects/timeline.md') } catch { /* no timeline */ }
})
</script>

<template>
  <div class="page">
    <header class="page-header">
      <h1 class="large-title">{{ state.user?.display_name || t('You', 'Yo') }}</h1>
      <p class="subheadline secondary">{{ t('What your brain knows about you, and how you’ve changed.', 'Lo que tu cerebro sabe de ti, y cómo has ido cambiando.') }}</p>
    </header>
    <div v-if="!tree" class="centre"><Spinner /></div>
    <template v-else>
      <section class="card">
        <header><Icon name="person" :size="18" class="tint" /><h2>{{ t('Profile', 'Perfil') }}</h2></header>
        <div v-if="profile" class="markdown" v-html="render(profile.body)" />
        <p v-else class="muted">{{ t('Nothing yet. When an AI learns something about you in a saved session, it asks you in Requests before adding it here.', 'Aún nada. Cuando una IA aprende algo de ti al guardar una sesión, te lo pregunta en Peticiones antes de añadirlo aquí.') }}</p>
        <div v-if="me.length" class="chips">
          <button v-for="n in me" :key="n.path" type="button" class="chip" @click="openNote(n.path)">{{ n.title }}</button>
        </div>
      </section>

      <section v-if="months.length" class="card">
        <header><Icon name="history" :size="18" class="tint" /><h2>{{ t('What you’ve built, month by month', 'Lo que has construido, mes a mes') }}</h2>
          <button type="button" class="more" @click="openNote('projects/timeline.md')">{{ t('Open', 'Abrir') }}</button></header>
        <div class="bars">
          <div v-for="m in months" :key="m.month" class="bar" :title="`${m.month}: ${m.n}`">
            <i :style="{ height: `${Math.max(4, (m.n / maxMonth) * 100)}%` }" />
            <span>{{ m.month.slice(2).replace('-', '/') }}</span>
          </div>
        </div>
      </section>

      <div class="two">
        <section class="card">
          <header><Icon name="globe" :size="18" class="tint" /><h2>{{ t('Your topics', 'Tus temas') }}</h2></header>
          <p v-if="!topics.length" class="muted">{{ t('Say «guarda el progreso» in a conversation about anything and it lands here, with how your views move over time.', 'Di «guarda el progreso» en una conversación sobre cualquier cosa y aparecerá aquí, con cómo cambian tus opiniones.') }}</p>
          <button v-for="n in topics" :key="n.path" type="button" class="row" @click="openNote(n.path)"><b>{{ n.title }}</b><span>{{ plain(n.summary) }}</span></button>
        </section>
        <section class="card">
          <header><Icon name="calendar" :size="18" class="tint" /><h2>{{ t('Saved sessions', 'Sesiones guardadas') }}</h2></header>
          <p v-if="!sessions.length" class="muted">{{ t('None yet.', 'Ninguna todavía.') }}</p>
          <button v-for="n in sessions" :key="n.path" type="button" class="row" @click="openNote(n.path)"><b>{{ n.title }}</b><span>{{ n.updated }} · {{ n.path.split('/sessions/')[0] }}</span></button>
          <p v-if="journal.length" class="footnote tertiary jlabel">{{ t('Journal', 'Diario') }}</p>
          <div class="chips"><button v-for="n in journal" :key="n.path" type="button" class="chip" @click="openNote(n.path)">{{ n.title }}</button></div>
        </section>
      </div>
    </template>
  </div>
</template>

<style scoped>
.centre { display: grid; place-items: center; padding: 40px; }
.card { background: var(--cell); border-radius: 24px; padding: 18px 20px; margin-bottom: 16px; }
.card header { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.card h2 { flex: 1; font-size: 17px; font-weight: 700; }
.more { font-size: 13px; color: var(--accent); font-weight: 600; }
.muted { color: var(--label-3); font-size: 14px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.chip { padding: 4px 11px; border-radius: 999px; background: var(--fill-3); font-size: 13px; color: var(--label); }
.chip:hover { background: var(--fill-2); }
.bars { display: flex; align-items: flex-end; gap: 6px; height: 140px; padding-top: 6px; }
.bar { flex: 1; height: 100%; display: flex; flex-direction: column; justify-content: flex-end; align-items: center; gap: 4px; min-width: 0; }
.bar i { width: 100%; max-width: 34px; border-radius: 6px 6px 3px 3px; background: linear-gradient(180deg, var(--purple), color-mix(in srgb, var(--purple) 45%, transparent)); }
.bar span { font-size: 10.5px; color: var(--label-3); white-space: nowrap; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.row { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; width: 100%; padding: 8px 6px; border-radius: 12px; text-align: left; color: var(--label); }
.row:hover { background: var(--fill-4); }
.row b { font-size: 15px; }
.row span { font-size: 12.5px; color: var(--label-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.jlabel { margin-top: 12px; }
.markdown { font-size: 15px; line-height: 1.5; }
.markdown :deep(h1) { display: none; }
.markdown :deep(ul) { padding-left: 20px; }
@media (max-width: 760px) { .two { grid-template-columns: 1fr; } }
</style>
