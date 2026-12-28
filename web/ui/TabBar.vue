<script setup>
import { computed, ref } from 'vue'
import Icon from './Icon.vue'
import ListRow from './ListRow.vue'
import ListSection from './ListSection.vue'
import Sheet from './Sheet.vue'
import { signOut as defaultSignOut } from './api.js'
import { t } from './i18n.js'

// Shared iOS 26 floating pill bottom tab bar for phones (< 768 px). Five tabs fit at most: an app
// with more screens passes the rest in `more`, and the last tab becomes "More", a sheet with
// those screens and the account (what the sidebar's user menu has on a wider window).
// items: [{ id, label, icon (string for @ui/Icon or Vue component), badge?, dot?, href? }]
// more: [{ header?, items: [{ id, label, icon, value?, dot? }] }]
const props = defineProps({
  items: { type: Array, required: true },
  active: { type: String, default: '' },
  more: { type: Array, default: null },
  user: { type: Object, default: null },
  onSignOut: { type: Function, default: null },
})
const emit = defineEmits(['select'])

const moreOpen = ref(false)
const moreItems = computed(() => (props.more || []).flatMap(s => s.items))
const inMore = computed(() => moreItems.value.some(i => i.id === props.active))
const tabs = computed(() => (props.more
  ? [...props.items, { id: '__more', label: t('More', 'Más'), icon: 'ellipsis', dot: moreItems.value.some(i => i.dot) }]
  : props.items))
const isOn = item => (item.id === '__more' ? inMore.value || moreOpen.value : props.active === item.id && !moreOpen.value)

function pick(item) {
  if (item.id === '__more') moreOpen.value = true
  else emit('select', item.id)
}
function pickMore(item) {
  moreOpen.value = false
  emit('select', item.id)
}
function leave() {
  moreOpen.value = false
  ;(props.onSignOut || defaultSignOut)()
}
</script>

<template>
  <div class="tb-dock">
    <slot name="above" />
    <nav class="tb-bar glass" role="tablist">
      <component
        :is="item.href ? 'a' : 'button'"
        v-for="item in tabs"
        :key="item.id"
        :href="item.href || undefined"
        :type="item.href ? undefined : 'button'"
        role="tab"
        :aria-selected="isOn(item)"
        :aria-haspopup="item.id === '__more' ? 'dialog' : undefined"
        class="tb-tab"
        :class="{ on: isOn(item) }"
        @click="!item.href && pick(item)"
      >
        <span class="tb-ico">
          <Icon v-if="typeof item.icon === 'string'" :name="item.icon" :size="22" :weight="isOn(item) ? 2.2 : 1.8" />
          <component :is="item.icon" v-else :size="22" :stroke-width="isOn(item) ? 2.2 : 1.8" />
          <i v-if="item.dot || item.badge" class="tb-dot" />
        </span>
        <span class="tb-label">{{ item.label }}</span>
      </component>
    </nav>
  </div>

  <Sheet v-if="more" v-model:open="moreOpen" :title="t('More', 'Más')">
    <ListSection v-for="(s, i) in more" :key="i" :header="s.header || ''" icons>
      <ListRow v-for="item in s.items" :key="item.id" :title="item.label" clickable :aria-current="active === item.id ? 'page' : undefined" @click="pickMore(item)">
        <template #leading>
          <span class="row-icon plain">
            <Icon v-if="typeof item.icon === 'string'" :name="item.icon" :size="24" :weight="1.8" />
            <component :is="item.icon" v-else :size="24" :stroke-width="1.8" />
          </span>
        </template>
        <template #trailing>
          <span v-if="item.value" class="row-value">{{ item.value }}</span>
          <i v-if="item.dot" class="tb-pending" />
          <Icon v-if="active === item.id" name="checkmark" :size="18" :weight="2.4" class="tint" />
        </template>
      </ListRow>
    </ListSection>
    <ListSection :header="user?.display_name || t('Account', 'Cuenta')" icons>
      <ListRow :title="t('Your account', 'Tu cuenta')" icon="person" tint="gray" href="/accounts" />
      <ListRow :title="t('Back to TPCloud', 'Volver a TPCloud')" icon="cloud" tint="blue" href="/" />
      <ListRow :title="t('Log out', 'Cerrar sesión')" icon="sign-out" tint="red" clickable destructive @click="leave" />
    </ListSection>
  </Sheet>
</template>

<style scoped>
.tb-dock {
  position: fixed;
  left: 0;
  right: 0;
  bottom: calc(10px + env(safe-area-inset-bottom));
  z-index: 50;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 0 12px;
  pointer-events: none;
}
@media (min-width: 768px) {
  .tb-dock { display: none; }
}
/* What scrolls under the bar fades out, instead of showing in pieces around it. */
.tb-dock::before {
  content: "";
  position: absolute;
  inset: -22px 0 calc(-10px - env(safe-area-inset-bottom));
  z-index: -1;
  background: linear-gradient(to top, var(--bg) 25%, transparent);
}
.tb-dock > :deep(*) { pointer-events: auto; }
.tb-bar {
  display: flex;
  width: 100%;
  max-width: 420px;
  padding: 4px;
  border-radius: 999px;
}
.tb-tab {
  position: relative;
  flex: 1 1 0;
  min-width: 0;
  height: 54px;
  padding: 0 2px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: -0.05px;
  color: var(--label);
  text-decoration: none;
  transition: background-color 0.25s, color 0.25s, transform 0.2s var(--spring);
}
.tb-tab.on {
  color: var(--accent);
  background: var(--fill-3);
}
.tb-tab:active { transform: scale(0.95); }
.tb-ico {
  position: relative;
  display: grid;
  place-items: center;
}
.tb-label {
  max-width: 100%;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.tb-dot {
  position: absolute;
  top: -2px;
  right: -5px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--red);
  box-shadow: 0 0 0 1.5px var(--glass-strong);
}
.tb-pending { width: 9px; height: 9px; flex-shrink: 0; border-radius: 50%; background: var(--red); }
</style>
