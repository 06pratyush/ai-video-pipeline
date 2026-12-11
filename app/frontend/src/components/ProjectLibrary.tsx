import { useProjectStore } from '@/stores/projectStore'
import { useQueueStore } from '@/stores/queueStore'
import { Project, SystemStatus } from '@/api/backend'
import type { Tool } from '@/App'
import Icon, { IconName } from './Icon'
import { alertDialog, confirmDialog } from './dialogs'

const TOOLS: { tool: Tool; label: string; icon: IconName; tile: string }[] = [
  { tool: 'models',    label: 'Models',    icon: 'models',    tile: 'linear-gradient(180deg, #5AA8E8, #2670AD)' },
  { tool: 'templates', label: 'Templates', icon: 'templates', tile: 'linear-gradient(180deg, #8FC8F2, #3B8ED6)' },
  { tool: 'batch',     label: 'Batch',     icon: 'batch',     tile: 'linear-gradient(180deg, #8A9AAC, #536477)' },
  { tool: 'longform',  label: 'Long-form', icon: 'longform',  tile: 'linear-gradient(180deg, #2E5E92, #172B42)' },
]

export default function ProjectLibrary({ onOpen, systemStatus }: {
  onOpen: (t: Tool) => void; systemStatus: SystemStatus | null
}) {
  const { projects, activeProjectId, setActiveProject, deleteProject } = useProjectStore()

  const handleDelete = async (p: Project) => {
    if (!await confirmDialog(`Delete "${p.name}"?`, 'This cannot be undone.', { confirm: 'Delete project', danger: true })) return
    try { await deleteProject(p.id) } catch (e) { alertDialog('The project was not deleted', String(e)) }
  }

  return (
    <aside className="w-64 shrink-0 relative flex flex-col border-r border-border-subtle">
      {/* The Arctic backdrop, under a veil dense enough to keep the text at AA. */}
      <div aria-hidden="true" className="absolute inset-0 overflow-hidden">
        <div className="absolute inset-0" style={{ background: 'linear-gradient(180deg, #7FA8D2 0%, #C4D9EE 45%, #9DB8D6 100%)' }} />
        <div className="absolute top-[120px] -right-[90px] w-[300px] h-[900px]" style={{
          borderRadius: '160px 0 0 0', transform: 'rotate(8deg)',
          background: 'repeating-linear-gradient(90deg, rgba(255,255,255,.35) 0 1px, transparent 1px 26px), repeating-linear-gradient(180deg, rgba(255,255,255,.22) 0 1px, transparent 1px 40px), linear-gradient(160deg, #5E86B3 0%, #2E527D 55%, #1B3557 100%)',
        }} />
        <div className="frost !absolute inset-0" style={{ background: 'var(--side-veil)' }} />
      </div>

      <div className="relative flex flex-col flex-1 min-h-0 gap-1 px-3 py-4">
        <button className="btn-secondary w-full mb-3" onClick={() => onOpen('new')}>
          <Icon name="plus" />New project
        </button>

        <div className="group-label px-3 pb-1">Projects</div>
        <div className="flex-1 min-h-0 overflow-y-auto flex flex-col gap-1">
          {projects.length === 0 && <p className="px-3 py-2 text-xs text-text-secondary">No projects yet</p>}
          {projects.map((p) => (
            <ProjectRow key={p.id} project={p} active={p.id === activeProjectId}
              onSelect={() => setActiveProject(p.id)} onDelete={() => handleDelete(p)} />
          ))}
        </div>

        <div className="group-label px-3 pt-4 pb-1">Tools</div>
        {TOOLS.map((t) => (
          <button key={t.tool} onClick={() => onOpen(t.tool)} className="side-row flex items-center gap-3 h-10 px-3 text-left shrink-0">
            <span className="grid place-items-center w-7 h-7 rounded-[7px] text-white shrink-0" style={{
              background: t.tile,
              boxShadow: 'inset 0 1px 0 rgba(255,255,255,.35), inset 0 -1px 0 rgba(0,0,0,.15), 0 1px 2px rgba(0,0,0,.25)',
            }}><Icon name={t.icon} /></span>
            {t.label}
          </button>
        ))}

        {systemStatus && <Services status={systemStatus} />}
      </div>
    </aside>
  )
}

function Services({ status }: { status: SystemStatus }) {
  const rows: { name: string; icon: IconName; up: boolean; off: string }[] = [
    { name: 'Ollama',  icon: 'script', up: status.services.ollama.running,  off: 'not running' },
    { name: 'ComfyUI', icon: 'frames', up: status.services.comfyui.running, off: 'starts with the first render' },
  ]
  return (
    <div className="glass !rounded-card mt-3 flex items-center gap-2.5 px-3 py-2.5 text-xs shrink-0">
      <span className="flex-1 font-medium">Services</span>
      {rows.map((r) => {
        const tip = `${r.name} · ${r.up ? 'running' : r.off}`
        return (
          <span key={r.name} className="tip tip-t tip-r relative grid place-items-center w-7 h-7 rounded-lg bg-bg-overlay text-text-secondary"
            tabIndex={0} role="img" data-tip={tip} aria-label={tip}>
            <Icon name={r.icon} />
            <span className={`absolute -right-0.5 -bottom-0.5 w-2 h-2 rounded-full ${r.up ? 'bg-success' : 'border-[1.5px] border-text-disabled bg-bg-surface'}`} />
          </span>
        )
      })}
    </div>
  )
}

const STATUS: Record<Project['status'], { label: string; cls: string }> = {
  idle:      { label: 'Draft',      cls: '' },
  queued:    { label: 'Queued',     cls: '' },
  running:   { label: 'Generating', cls: 'text-accent' },
  done:      { label: 'Rendered',   cls: 'text-success' },
  error:     { label: 'Failed',     cls: 'text-error' },
  cancelled: { label: 'Cancelled',  cls: '' },
}

function ProjectRow({ project, active, onSelect, onDelete }: {
  project: Project; active: boolean; onSelect: () => void; onDelete: () => void
}) {
  const live = useQueueStore((s) => s.progress[project.id])
  const status = STATUS[project.status] ?? STATUS.idle
  const pct = project.status === 'running' && live ? Math.round(live.progress * 100) : null

  return (
    <div className={`side-row group flex items-center shrink-0 ${active ? 'is-active' : ''}`}>
      <button onClick={onSelect} aria-current={active} title={project.name} className="flex-1 min-w-0 min-h-12 px-3 py-1.5 text-left rounded-lg">
        <span className="block font-medium truncate">{project.name}</span>
        <span className="flex items-center gap-1 text-xs text-text-secondary">
          <Icon name="scenes" size={12} />{project.num_scenes}
          <span aria-hidden="true">·</span>
          <span className={status.cls}>{status.label}{pct !== null && ` ${pct}%`}</span>
        </span>
        {pct !== null && <span className="bar !h-1 block mt-1"><span className="block" style={{ width: `${pct}%` }} /></span>}
      </button>
      <button className="icon-btn icon-btn-danger mr-1 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
        aria-label={`Delete ${project.name}`} onClick={onDelete}><Icon name="trash" /></button>
    </div>
  )
}
