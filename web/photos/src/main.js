import { createApp } from 'vue'
import '@ui/styles.css'
import '@ui/noZoom.js'
import App from './App.vue'
import { useHomeRoute } from '@ui/homeRoute.js'

createApp(App).mount('#app')

// At home, its photos, thumbnails and files come straight from the local address.
useHomeRoute()
