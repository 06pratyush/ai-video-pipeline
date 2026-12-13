import { useState, useEffect } from 'react'
import SetupScreen    from './components/SetupScreen'
import BootScreen     from './components/BootScreen'
import OnboardingCard from './components/OnboardingCard'
import ProjectLibrary from './components/ProjectLibrary'
import ScriptEditor   from './components/ScriptEditor'
import ScenesGrid     from './components/ScenesGrid'
import CharactersPanel from './components/CharactersPanel'
import RenderPanel    from './components/RenderPanel'
import GenerationQueue from './components/GenerationQueue'
import NewProjectModal from './components/NewProjectModal'
import ModelBrowser   from './components/ModelBrowser'
import TemplateBrowser from './components/TemplateBrowser'
import BatchModal     from './components/BatchModal'
import VersionHistory from './components/VersionHistory'
import LongFormModal  from './components/LongFormModal'
import UpdateBanner   from './components/UpdateBanner'
import TitleBar       from './components/TitleBar'
import ProjectHeader, { Tab } from './components/ProjectHeader'
import CommandPalette from './components/CommandPalette'
import EmptyState     from './components/EmptyState'
import { DialogHost } from './components/dialogs'
import { useActiveProject, useProjectStore } from './stores/projectStore'
import { useModelStore }   from './stores/modelStore'
import { VramStatus, api } from './api/backend'

type AppState = 'checking' | 'setup' | 'booting' | 'onboarding' | 'main'
export type Tool = 'new' | 'models' | 'templates' | 'batch' | 'longform' | 'versions'

const ONBOARDING_KEY = 'avs_skip_onboarding'

// ?setup=1 forces the setup screen, for previewing it in a browser.
const FORCE_SETUP = new URLSearchParams(window.location.search).get('setup') === '1'

export default function App() {
  const [appState, setAppState] = useState<AppState>(() =>
    FORCE_SETUP ? 'setup' : window.electronAPI ? 'checking' : 'booting')
  const [tab,     setTab]     = useState<Tab>('script')
  const [tool,    setTool]    = useState<Tool | null>(null)
  const [palette, setPalette] = useState(false)
  const [vram,    setVram]    = useState<VramStatus | null>(null)
  const { fetchProjects, projects, loading, error } = useProjectStore()
  const project = useActiveProject()
  const { systemStatus, fetchStatus } = useModelStore()

  // Poll VRAM and service health while the main app is visible
  useEffect(() => {
    if (appState !== 'main') return
    const tick = () => {
      if (document.hidden) return
      api.system.vram().then(setVram).catch(() => {})
      fetchStatus()
    }
    tick()
    const id = setInterval(tick, 15_000)
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(id)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [appState, fetchStatus])

  // Asked, not waited for. This used to start on the setup screen and wait to be told
  // otherwise, and mounting that screen starts the installer, so every launch ran it.
  useEffect(() => {
    if (appState !== 'checking') return
    window.electronAPI!.isSetupNeeded()
      .then((needed) => setAppState(needed ? 'setup' : 'booting'))
      .catch(() => setAppState('booting'))
  }, [appState])

  useEffect(() => {
    if (appState !== 'main') return
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPalette((v) => !v)
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [appState])

  const handleBootReady = () => {
    fetchProjects()
    const skip = localStorage.getItem(ONBOARDING_KEY) === 'true'
    setAppState(skip ? 'main' : 'onboarding')
  }

  const handleOnboardingDismiss = (dontShow: boolean) => {
    if (dontShow) localStorage.setItem(ONBOARDING_KEY, 'true')
    setAppState('main')
  }

  if (appState === 'checking')   return <div className="h-full drag-region" />
  if (appState === 'setup')      return <SetupScreen onComplete={() => setAppState('booting')} />
  if (appState === 'booting')    return <BootScreen onReady={handleBootReady} />
  if (appState === 'onboarding') return <OnboardingCard onDismiss={handleOnboardingDismiss} />

  const close = () => setTool(null)

  return (
    <div className="flex flex-col h-full">
      <TitleBar systemStatus={systemStatus} vram={vram} onSearch={() => setPalette(true)} />
      <UpdateBanner />

      <div className="flex flex-1 min-h-0">
        <ProjectLibrary onOpen={setTool} systemStatus={systemStatus} />

        <main className="flex-1 flex flex-col min-w-0 relative isolate">
          <div aria-hidden="true" className="absolute inset-0 -z-10" style={{ background: 'var(--ambient)' }} />
          {project ? (
            <>
              <ProjectHeader tab={tab} onTab={setTab} onOpenVersions={() => setTool('versions')} />
              <div className="flex-1 min-h-0">
                {/* Keyed, so leaving a project unmounts its editor, which saves what was typed. */}
                {tab === 'script' && <ScriptEditor key={project.id} />}
                {tab === 'scenes' && <ScenesGrid />}
                {tab === 'cast'   && <CharactersPanel />}
                {tab === 'render' && <RenderPanel key={project.id} />}
              </div>
            </>
          ) : error ? (
            <EmptyState icon="alert" title="Your projects could not be loaded" body={error}
              action="Try again" onAction={fetchProjects} />
          ) : projects.length > 0 || loading ? (
            <EmptyState icon="scenes" title="Pick a project"
              body="Choose one on the left, or press Ctrl K to search." />
          ) : (
            <EmptyState icon="ai" title="Make your first video"
              body="Start a project, paste a script, and the models on this computer do the rest."
              action="New project" onAction={() => setTool('new')} />
          )}
          <GenerationQueue />
        </main>
      </div>

      {palette && <CommandPalette onClose={() => setPalette(false)} onTool={setTool} onTab={setTab} />}
      {tool === 'new'       && <NewProjectModal onClose={close} />}
      {tool === 'models'    && <ModelBrowser    onClose={close} />}
      {tool === 'templates' && <TemplateBrowser onClose={close} />}
      {tool === 'batch'     && <BatchModal      onClose={close} />}
      {tool === 'versions'  && <VersionHistory  onClose={close} />}
      {tool === 'longform'  && <LongFormModal   onClose={close} />}
      <DialogHost />
    </div>
  )
}
