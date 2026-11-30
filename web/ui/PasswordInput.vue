<script setup>
import { ref } from 'vue'
import Icon from './Icon.vue'
import { t } from './i18n.js'

// A password field with an eye to show what's typed (and hide it again), for checking it before
// sending. Attributes (class, placeholder, autocomplete, aria-label, events) go to the input.
defineOptions({ inheritAttrs: false })
const model = defineModel({ type: String, default: '' })
const shown = ref(false)
const input = ref(null)
defineExpose({ focus: () => input.value?.focus() })
</script>

<template>
  <span class="password-field">
    <input ref="input" v-model="model" v-bind="$attrs" :type="shown ? 'text' : 'password'" autocapitalize="off" spellcheck="false" />
    <button
      type="button"
      class="password-eye"
      :aria-label="shown ? t('Hide password', 'Ocultar contraseña') : t('Show password', 'Mostrar contraseña')"
      :aria-pressed="shown"
      @mousedown.prevent
      @click="shown = !shown"
    >
      <Icon :name="shown ? 'eye-slash' : 'eye'" :size="20" />
    </button>
  </span>
</template>

<style>
.password-field { display: flex; align-items: center; gap: 6px; flex: 1 1 auto; min-width: 0; align-self: stretch; }
.password-field > input { flex: 1 1 auto; min-width: 0; }
.password-eye {
  flex: 0 0 auto; display: grid; place-items: center; width: 34px; height: 34px; margin-right: -6px;
  border: 0; border-radius: 50%; background: transparent; color: var(--label-2); cursor: pointer; padding: 0;
}
.password-eye:hover { background: var(--fill-4); color: var(--label); }
.password-eye:focus-visible { outline: 3px solid color-mix(in srgb, var(--accent) 55%, transparent); outline-offset: 1px; }
</style>
