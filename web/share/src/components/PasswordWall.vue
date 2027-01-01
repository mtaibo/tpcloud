<script setup>
import { ref } from 'vue'
import { Lock } from 'lucide-vue-next'
import Spinner from '@ui/Spinner.vue'
import PasswordInput from '@ui/PasswordInput.vue'
import Welcome from '@ui/Welcome.vue'

const props = defineProps({ token: String, label: String, locked: Boolean })
const emit = defineEmits(['authenticated'])

const password = ref('')
const error = ref('')
const loading = ref(false)
// Locked after three wrong passwords: nothing more to try until the owner sets a new one.
const locked = ref(props.locked)
if (props.locked) error.value = 'This link locked itself after three wrong passwords. Ask whoever shared it to set a new password.'

async function submit() {
  if (!password.value || locked.value) return
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(`/share/api/share/${props.token}/auth`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: password.value }),
    })
    if (!res.ok) {
      error.value = res.status === 423
        ? 'This link locked itself after three wrong passwords. Ask whoever shared it to set a new password.'
        : res.status === 429 ? 'Too many tries. Wait a few minutes and try again.' : 'Incorrect password'
      if (res.status === 423) locked.value = true
      return
    }
    const { session_token } = await res.json()
    localStorage.setItem(`share-session-${props.token}`, session_token)
    emit('authenticated', session_token)
  } catch {
    error.value = 'No connection. Try again.'
  } finally {
    loading.value = false
  }
}

function onKeydown(e) {
  if (e.key === 'Enter') submit()
}
</script>

<template>
  <Welcome>
    <form class="content" :class="{ shake: !!error }" @submit.prevent="submit">
      <span class="lock"><Lock :size="28" :stroke-width="1.8" /></span>
      <h1 class="title-1">{{ label || 'Protected Folder' }}</h1>
      <p class="subheadline secondary">Whoever shared this protected it with a password. Enter it to continue.</p>
      <div class="field">
        <PasswordInput
          v-model="password"
          class="row-input"
          placeholder="Password"
          autocomplete="current-password"
          autofocus
          @input="error = ''"
        />
      </div>
      <p v-if="error" class="footnote danger">{{ error }}</p>
      <button type="submit" class="btn btn-prominent block" :disabled="loading || !password || locked">
        <Spinner v-if="loading" :size="18" />
        <span v-else>Continue</span>
      </button>
    </form>
  </Welcome>
</template>

<style scoped>
.content { width: 100%; display: flex; flex-direction: column; align-items: center; gap: 12px; text-align: center; }
.lock { width: 68px; height: 68px; display: grid; place-items: center; border-radius: 50%; background: var(--fill-3); margin-bottom: 8px; }
.field { display: flex; align-items: center; width: 100%; height: 50px; padding: 0 18px; margin-top: 14px; border-radius: 16px; background: var(--fill-3); }
.field :deep(input) { width: 100%; border: none; outline: none; background: none; }
.content .btn { margin-top: 6px; }
</style>
