import { app, BrowserWindow, dialog, shell, ipcMain } from 'electron'
import { delimiter, join, resolve } from 'path'
import { spawn, spawnSync, ChildProcess } from 'child_process'
import { closeSync, existsSync, openSync } from 'fs'
import { engineRoot, isDev, needsSetup, syncEngine, venvPython } from './root'

let win: BrowserWindow | null = null
let daemonProcess: ChildProcess | null = null
let bootstrapProcess: ChildProcess | null = null

// Matches --text-1 in src/index.css. The bar itself is drawn by the page, behind the buttons.
const CAPTION_SYMBOLS = { light: '#172B42', dark: '#F2F7FC' }
const overlay = (theme: 'light' | 'dark') =>
  ({ color: '#00000000', symbolColor: CAPTION_SYMBOLS[theme], height: 47 })

// ── Window ─────────────────────────────────────────────────────────────────────
function createWindow(setupMode = false) {
  win = new BrowserWindow({
    width:  setupMode ? 860 : 1400,
    height: setupMode ? 560 : 900,
    minWidth:  setupMode ? 720 : 1024,
    minHeight: setupMode ? 480 : 700,
    backgroundColor: '#101722',
    // The page draws its own 48 px title bar. Windows keeps real caption buttons over it
    // (a frameless window had none at all); macOS keeps its traffic lights; Linux keeps
    // the window manager's own frame.
    ...(process.platform === 'win32'  ? { titleBarStyle: 'hidden' as const, titleBarOverlay: overlay('dark') } : {}),
    ...(process.platform === 'darwin' ? { titleBarStyle: 'hiddenInset' as const, trafficLightPosition: { x: 20, y: 17 } } : {}),
    resizable: true,
    webPreferences: {
      preload: join(__dirname, 'preload.js'),
      nodeIntegration: false,
      contextIsolation: true,
    },
    show: false,
  })

  if (isDev) {
    win.loadURL('http://localhost:5173')
  } else {
    win.loadFile(join(__dirname, '../dist/index.html'))
  }

  win.once('ready-to-show', () => win?.show())
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/.test(url)) shell.openExternal(url)
    return { action: 'deny' }
  })
}

ipcMain.on('window:theme', (e, theme: unknown) => {
  if (process.platform !== 'win32') return
  BrowserWindow.fromWebContents(e.sender)?.setTitleBarOverlay(overlay(theme === 'light' ? 'light' : 'dark'))
})

// ── Python ────────────────────────────────────────────────────────────────────
/**
 * A Python to run setup with. The first one on PATH may be too new for the speech engine, and
 * the installer deliberately leaves the one it adds off PATH, so the versions that work are
 * looked for by name first. The same three as installer/bootstrap.py.
 */
function findPython(): { command: string; args: string[] } {
  if (process.platform !== 'win32') return { command: 'python3', args: [] }
  const versions = ['3.11', '3.12', '3.10']
  const homes = [
    process.env.LOCALAPPDATA && join(process.env.LOCALAPPDATA, 'Programs', 'Python'),
    process.env.ProgramFiles,
  ]
  for (const version of versions) {
    for (const home of homes) {
      const command = home && join(home, `Python${version.replace('.', '')}`, 'python.exe')
      if (command && existsSync(command)) return { command, args: [] }
    }
    const tried = spawnSync('py', [`-${version}`, '-c', ''], { windowsHide: true, timeout: 10_000 })
    if (tried.status === 0) return { command: 'py', args: [`-${version}`] }
  }
  return { command: 'python', args: [] }
}

// ── Bootstrap IPC ─────────────────────────────────────────────────────────────
function startBootstrap() {
  const root = engineRoot()
  const send = (msg: unknown) => win?.webContents.send('setup:message', msg)

  const python = findPython()
  const child = spawn(python.command, [...python.args, join(root, 'installer', 'bootstrap.py')],
    { cwd: root, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true })
  bootstrapProcess = child

  child.stdout.setEncoding('utf8')
  child.stderr.setEncoding('utf8')

  let buffer = ''
  child.stdout.on('data', (chunk: string) => {
    buffer += chunk
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''
    for (const line of lines) {
      const trimmed = line.trim()
      if (!trimmed) continue
      try {
        const msg = JSON.parse(trimmed)
        send(msg)
        // When complete, resize window and start daemon
        if (msg.step === 'complete') {
          win?.setMinimumSize(1024, 700)
          win?.setSize(1400, 900)
          win?.center()
          startDaemon()
        }
      } catch {
        // Not JSON — send as log line
        send({ step: 'log', message: trimmed })
      }
    }
  })

  child.stderr.on('data', (chunk: string) => {
    for (const line of chunk.split('\n').filter(Boolean)) {
      send({ step: 'log', message: `[stderr] ${line}` })
    }
  })

  // Raised when there is no Python to run. Unhandled, it takes the whole app down.
  child.on('error', () => send({
    step: 'fatal',
    message: 'Python was not found. Install Python 3.11 from python.org, tick "Add Python to PATH", then try again.',
  }))

  child.on('exit', (code) => {
    if (code) send({ step: 'fatal', message: `Setup stopped (exit code ${code}). The installation log has the details.` })
  })
}

ipcMain.handle('setup:needed', () => needsSetup())
ipcMain.handle('setup:start', () => startBootstrap())

// ── Daemon ────────────────────────────────────────────────────────────────────
function startDaemon() {
  if (isDev || daemonProcess || needsSetup()) return  // dev: started by hand or by start.bat

  const root = engineRoot()
  // Kept, because "the engine did not answer" is otherwise impossible to diagnose.
  const log = openSync(join(root, 'daemon.log'), 'w')
  const child = spawn(
    venvPython(),
    ['-m', 'uvicorn', 'app.backend.main:app', '--host', '127.0.0.1', '--port', '7860'],
    {
      cwd: root,
      stdio: ['ignore', log, log],
      windowsHide: true,
      // Setup puts FFmpeg here when the system has none.
      env: { ...process.env, PATH: `${process.env.PATH ?? ''}${delimiter}${join(root, 'app', 'runtime', 'ffmpeg')}` },
    }
  )
  closeSync(log)
  daemonProcess = child
  child.on('error', () => { daemonProcess = null })
  child.on('exit', () => { if (daemonProcess === child) daemonProcess = null })
}

/**
 * Stop a process and everything it started. On Windows kill() ends the one process, and
 * the engine's ComfyUI would live on, holding the GPU with nothing left to talk to it.
 */
function stopTree(child: ChildProcess | null) {
  if (!child?.pid || child.exitCode !== null) return
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true })
  } else {
    child.kill()
  }
}

function stopDaemon() {
  stopTree(daemonProcess)
  daemonProcess = null
  stopTree(bootstrapProcess)
  bootstrapProcess = null
}

// ── App lifecycle ─────────────────────────────────────────────────────────────
app.whenReady().then(() => {
  try {
    syncEngine()
  } catch (e) {
    dialog.showErrorBox('AI Video Studio could not prepare its files', `${engineRoot()}\n\n${e}`)
  }
  createWindow(!isDev && needsSetup())
  startDaemon()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow()
      startDaemon()
    }
  })
})

app.on('window-all-closed', () => {
  stopDaemon()
  if (process.platform !== 'darwin') app.quit()
})

app.on('before-quit', stopDaemon)

// ── Shell IPC ──────────────────────────────────────────────────────────────────
// The engine reports paths relative to its own folder; the shell only takes absolute ones.
ipcMain.handle('shell:open-path',      (_e, path: string) => shell.openPath(resolve(engineRoot(), path)))
ipcMain.handle('shell:show-in-folder', (_e, path: string) => shell.showItemInFolder(resolve(engineRoot(), path)))
