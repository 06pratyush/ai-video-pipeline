import { create } from 'zustand'

export type Theme = 'light' | 'dark'

// Also read by the inline script in index.html, which sets the theme before first paint.
const KEY = 'avs_theme'

function apply(theme: Theme) {
  document.documentElement.dataset.theme = theme
  // Electron draws the Windows caption buttons itself, so it has to be told.
  window.electronAPI?.setTheme?.(theme)
}

const initial: Theme = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'
apply(initial)

export const useThemeStore = create<{ theme: Theme; toggle: () => void }>((set, get) => ({
  theme: initial,
  toggle: () => {
    const theme: Theme = get().theme === 'dark' ? 'light' : 'dark'
    try { localStorage.setItem(KEY, theme) } catch { /* private mode: lasts this session */ }
    apply(theme)
    set({ theme })
  },
}))
