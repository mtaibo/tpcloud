import { reactive } from 'vue'
import { get } from './api.js'

// What several screens show: the brain's state and how many requests wait for the owner.
export const state = reactive({ status: null, user: null, error: '' })

export async function refreshStatus() {
  try {
    state.status = await get('/status')
    state.error = ''
  } catch (e) {
    state.error = e.message
  }
  return state.status
}
