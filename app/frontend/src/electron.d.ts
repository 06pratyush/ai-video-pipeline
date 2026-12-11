/** The bridge electron/preload.ts exposes. Undefined when the UI runs in a plain browser. */
interface ElectronAPI {
  openPath: (path: string) => Promise<string>
  showInFolder: (path: string) => Promise<void>
  platform: string
  setTheme: (theme: 'light' | 'dark') => void
  isSetupNeeded: () => Promise<boolean>
  startSetup: () => void
  onSetupMessage: (cb: (msg: any) => void) => () => void
}

interface Window {
  electronAPI?: ElectronAPI
}
