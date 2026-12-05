import { t } from '@ui/i18n.js'

// Verified Bseed T34 (BK7231N) pin maps.
// Sending explicit pin arrays keeps 1-click presets compatible with both older and newer API builds.
export const SWITCH_PRESETS = {
    1: {
        key: 'bseed_1g',
        presetId: 0,
        channels: 1,
        get name() { return t('Bseed 1G (1 button)', 'Bseed 1G (1 botón)') },
        get shortName() { return t('1 button (1G)', '1 botón (1G)') },
        pins: {
            channels: 1,
            led_net: 7,
            backlight: 9,
            zero_cross: 23,
            btn: [8, 255],
            led: [20, 255],
            relay: [24, 255],
        },
    },
    2: {
        key: 'bseed_2g',
        presetId: 1,
        channels: 2,
        get name() { return t('Bseed 2G (2 buttons)', 'Bseed 2G (2 botones)') },
        get shortName() { return t('2 buttons (2G)', '2 botones (2G)') },
        pins: {
            channels: 2,
            led_net: 7,
            backlight: 9,
            zero_cross: 23,
            btn: [6, 10],
            led: [255, 22],
            relay: [24, 20],
        },
    },
}

export function presetForChannels(channels) {
    return SWITCH_PRESETS[Number(channels) === 2 ? 2 : 1]
}

export function pinsToForm(pins) {
    return {
        channels: Number(pins.channels ?? 1),
        led_net: Number(pins.led_net ?? 7),
        backlight: Number(pins.backlight ?? 9),
        zero_cross: Number(pins.zero_cross ?? 23),
        btn0: Number(pins.btn?.[0] ?? 8),
        btn1: Number(pins.btn?.[1] ?? 255),
        led0: Number(pins.led?.[0] ?? 20),
        led1: Number(pins.led?.[1] ?? 255),
        relay0: Number(pins.relay?.[0] ?? 24),
        relay1: Number(pins.relay?.[1] ?? 255),
    }
}

export function formToPins(form) {
    const ch = Number(form.channels) >= 2 ? 2 : 1
    return {
        channels: ch,
        led_net: Number(form.led_net),
        backlight: Number(form.backlight),
        zero_cross: Number(form.zero_cross),
        btn: [Number(form.btn0), ch >= 2 ? Number(form.btn1) : 255],
        led: [Number(form.led0), ch >= 2 ? Number(form.led1) : 255],
        relay: [Number(form.relay0), ch >= 2 ? Number(form.relay1) : 255],
    }
}
