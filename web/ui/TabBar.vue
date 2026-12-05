<script setup>
import Icon from './Icon.vue'

// Shared iOS 26 floating pill bottom tab bar for phones (< 768 px).
// Accepts items: [{ id, label, icon (string for @ui/Icon or Vue component), badge?, dot?, href? }]
defineProps({
  items: { type: Array, required: true },
  active: { type: String, default: '' },
})
const emit = defineEmits(['select'])
</script>

<template>
  <div class="tb-dock">
    <slot name="above" />
    <nav class="tb-bar glass" role="tablist">
      <component
        :is="item.href ? 'a' : 'button'"
        v-for="item in items"
        :key="item.id"
        :href="item.href || undefined"
        :type="item.href ? undefined : 'button'"
        role="tab"
        :aria-selected="active === item.id"
        class="tb-tab"
        :class="{ on: active === item.id }"
        @click="!item.href && emit('select', item.id)"
      >
        <span class="tb-ico">
          <Icon
            v-if="typeof item.icon === 'string'"
            :name="item.icon"
            :size="22"
            :weight="active === item.id ? 2.2 : 1.8"
          />
          <component
            :is="item.icon"
            v-else
            :size="22"
            :stroke-width="active === item.id ? 2.2 : 1.8"
          />
          <i v-if="item.dot || item.badge" class="tb-dot" />
        </span>
        <span class="tb-label">{{ item.label }}</span>
      </component>
    </nav>
  </div>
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
.tb-dock > :deep(*) { pointer-events: auto; }
.tb-bar {
  display: flex;
  max-width: 100%;
  padding: 4px;
  border-radius: 999px;
}
.tb-tab {
  position: relative;
  min-width: 66px;
  width: 78px;
  height: 54px;
  padding: 0 6px;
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
@media (max-width: 400px) {
  .tb-tab { min-width: 58px; width: 68px; }
}
</style>
