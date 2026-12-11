import { contextBridge, ipcRenderer } from 'electron'

contextBridge.exposeInMainWorld('electronAPI', {
  // Shell helpers
  openPath:     (path: string) => ipcRenderer.invoke('shell:open-path', path),
  showInFolder: (path: string) => ipcRenderer.invoke('shell:show-in-folder', path),
  platform:     process.platform,

  // Windows draws the caption buttons, so it has to know the theme
  setTheme: (theme: 'light' | 'dark') => ipcRenderer.send('window:theme', theme),

  // Setup / bootstrap
  startSetup: () => ipcRenderer.invoke('setup:start'),
  isSetupNeeded: () => ipcRenderer.invoke('setup:needed'),
  onSetupMessage: (cb: (msg: unknown) => void) => {
    const handler = (_: Electron.IpcRendererEvent, msg: unknown) => cb(msg)
    ipcRenderer.on('setup:message', handler)
    return () => ipcRenderer.removeListener('setup:message', handler)
  },
})
