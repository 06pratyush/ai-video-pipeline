// Arctic Ice Glass. The values live in src/index.css as CSS variables, one set per theme;
// this file only gives them Tailwind names. Variables hold "r g b" triplets so that
// opacity modifiers such as bg-accent/10 keep working.
const token = (name) => `rgb(var(--${name}) / <alpha-value>)`

/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: {
          base:    token('bg'),
          surface: token('surface'),
          raised:  token('bg'),
          overlay: token('surface-2'),
          muted:   token('surface-3'),
        },
        border: {
          subtle: token('border'),
          base:   token('border-strong'),
          strong: token('text-3'),
        },
        text: {
          primary:   token('text-1'),
          secondary: token('text-2'),
          muted:     token('text-2'),
          disabled:  token('text-3'),
        },
        accent: {
          DEFAULT: token('accent'),
          hover:   token('accent-hover'),
          soft:    token('accent-soft'),
          on:      token('on-accent'),
        },
        success: { DEFAULT: token('success'), soft: token('success-soft') },
        warning: { DEFAULT: token('warning'), soft: token('warning-soft') },
        error:   { DEFAULT: token('error'),   soft: token('error-soft') },
        info:    { DEFAULT: token('accent'),  soft: token('accent-soft') },
      },
      fontFamily: {
        sans: ['"Geist Variable"', 'Inter', 'system-ui', 'sans-serif'],
        mono: ['"Geist Mono Variable"', 'Consolas', 'monospace'],
      },
      borderRadius: { card: '12px', glass: '16px', hero: '20px' },
      animation: {
        'fade-in':  'fadeIn 0.15s ease-out',
        'scale-in': 'scaleIn 0.2s ease-out',
        'slide-up': 'slideUp 0.2s ease-out',
      },
      keyframes: {
        fadeIn:  { from: { opacity: '0' }, to: { opacity: '1' } },
        scaleIn: { from: { opacity: '0', transform: 'scale(0.98)' }, to: { opacity: '1', transform: 'none' } },
        slideUp: { from: { opacity: '0', transform: 'translateY(8px)' }, to: { opacity: '1', transform: 'none' } },
      },
    },
  },
  plugins: [],
}
