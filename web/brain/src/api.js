import { api as raw } from '@ui/api.js'

// Brain's API lives under /brain/api; the session is TPCloud's own (the gateway checks it first).
export const api = (path, options) => raw(`/brain/api${path}`, options)

export const get = path => api(path)
export const send = (method, path, body) => api(path, { method, body })

export async function text(path) {
  const res = await fetch(`/brain/api${path}`)
  if (!res.ok) throw new Error(`${res.status}`)
  return res.text()
}
