import { app } from 'electron'
import { join, resolve } from 'path'
import { cpSync, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'fs'

export const isDev = process.env.NODE_ENV === 'development'

/**
 * The folder the engine lives in: app/backend, app/runtime, app/projects and so on, laid
 * out as in the repository, because the Python code finds its files by that shape.
 *
 * A checkout uses itself (dev mode, or AIVS_ROOT, which start.bat sets). An installed copy
 * must not use its own resources folder: an upgrade replaces it and the portable build
 * unpacks a fresh one on every launch, which would take the models and projects with it.
 * So the packaged sources are copied out to a folder that stays put, once per version.
 */
export function engineRoot(): string {
  if (process.env.AIVS_ROOT) return resolve(process.env.AIVS_ROOT)
  if (isDev) return resolve(__dirname, '../../..')
  // Not userData on Windows: that is the roaming profile, and this grows to tens of GB.
  const base = process.platform === 'win32' && process.env.LOCALAPPDATA
    ? join(process.env.LOCALAPPDATA, 'ai-video-studio')
    : app.getPath('userData')
  return join(base, 'studio')
}

/** Copy the packaged engine sources out, if this version has not done so yet. */
export function syncEngine(): void {
  if (isDev || process.env.AIVS_ROOT) return
  const root = engineRoot()
  const stamp = join(root, '.version')
  const version = app.getVersion()
  if (existsSync(stamp) && readFileSync(stamp, 'utf8') === version) return
  mkdirSync(root, { recursive: true })
  // Copies over the top and deletes nothing, so projects, models and imported skills stay.
  cpSync(join(process.resourcesPath, 'studio'), root, { recursive: true, force: true })
  writeFileSync(stamp, version)
}

const isWin = process.platform === 'win32'

const pythonIn = (venv: string) =>
  isWin ? join(venv, 'Scripts', 'python.exe') : join(venv, 'bin', 'python')

/**
 * Whether the engine could start on this environment. The interpreter alone proves nothing:
 * a setup that was interrupted leaves one behind with no packages in it.
 */
function isReady(venv: string): boolean {
  if (!existsSync(pythonIn(venv))) return false
  if (isWin) return existsSync(join(venv, 'Lib', 'site-packages', 'fastapi'))
  const lib = join(venv, 'lib')
  return existsSync(lib) && readdirSync(lib).some((d) => existsSync(join(lib, d, 'site-packages', 'fastapi')))
}

/** The environment setup builds, or a checkout's own venv311 when that is the one that works. */
function engineVenv(): string {
  const built = join(engineRoot(), 'app', 'runtime', 'python')
  const own = join(engineRoot(), 'venv311')
  return !isReady(built) && isReady(own) ? own : built
}

export function venvPython(): string {
  return process.env.AIVS_PYTHON || pythonIn(engineVenv())
}

export function needsSetup(): boolean {
  if (process.env.AIVS_PYTHON) return !existsSync(process.env.AIVS_PYTHON)  // start.bat tried it
  return !isReady(engineVenv())
}
