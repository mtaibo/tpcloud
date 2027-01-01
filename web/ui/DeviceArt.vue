<script setup>
// A device as a small drawing, so yours are told apart at a glance. `off`: with its screen dark.
defineProps({ kind: { type: String, default: '' }, off: { type: Boolean, default: false } })
</script>

<template>
  <svg width="100" height="68" viewBox="0 0 100 68" aria-hidden="true">
    <defs><linearGradient id="screen" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#8fb8ee" /><stop offset="1" stop-color="#2c4f92" /></linearGradient></defs>
    <g v-if="kind === 'phone'">
      <rect x="33" y="3" width="34" height="62" rx="8" fill="#55585f" /><rect x="36" y="6" width="28" height="56" rx="5.5" :fill="off ? '#25272c' : 'url(#screen)'" /><rect x="45" y="9" width="10" height="3" rx="1.5" fill="#1b1d22" />
    </g>
    <g v-else-if="kind === 'tablet'">
      <rect x="25" y="2" width="50" height="64" rx="6" fill="#55585f" /><rect x="29" y="6" width="42" height="56" rx="3" :fill="off ? '#25272c' : 'url(#screen)'" />
    </g>
    <g v-else-if="kind === 'computer'">
      <rect x="8" y="3" width="84" height="47" rx="5" fill="#55585f" /><rect x="12" y="7" width="76" height="39" rx="2" :fill="off ? '#25272c' : 'url(#screen)'" /><path d="M43 50h14l2 10H41z" fill="#8c8f96" /><rect x="33" y="60" width="34" height="4" rx="2" fill="#a9acb3" />
    </g>
    <g v-else-if="kind === 'server'">
      <rect x="14" y="8" width="72" height="24" rx="6" fill="#55585f" /><rect x="14" y="36" width="72" height="24" rx="6" fill="#55585f" /><path d="M46 20h30M46 48h30" stroke="#7d8087" stroke-width="3" stroke-linecap="round" /><circle cx="25" cy="20" r="3.5" :fill="off ? '#25272c' : '#8fb8ee'" /><circle cx="25" cy="48" r="3.5" :fill="off ? '#25272c' : '#8fb8ee'" />
    </g>
    <g v-else>
      <rect x="16" y="6" width="68" height="46" rx="5" fill="#55585f" /><rect x="20" y="10" width="60" height="38" rx="2" :fill="off ? '#25272c' : 'url(#screen)'" /><path d="M6 54h88c0 5-3 7-7 7H13c-4 0-7-2-7-7z" fill="#a9acb3" /><path d="M42 54h16c0 2-1 3-3 3H45c-2 0-3-1-3-3z" fill="#7d8087" />
    </g>
  </svg>
</template>
