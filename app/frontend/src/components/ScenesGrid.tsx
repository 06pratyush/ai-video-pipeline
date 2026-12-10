import { useActiveProject, useProjectStore } from '@/stores/projectStore'
import { Scene } from '@/api/backend'
import EmptyState from './EmptyState'
import Icon, { IconName } from './Icon'

const STATUS: Record<string, { label: string; cls: string; icon?: IconName }> = {
  pending:    { label: 'Draft',      cls: 'badge-muted' },
  generating: { label: 'Generating', cls: 'badge-info',    icon: 'ai' },
  done:       { label: 'Rendered',   cls: 'badge-success', icon: 'check' },
  error:      { label: 'Failed',     cls: 'badge-error',   icon: 'alert' },
  locked:     { label: 'Locked',     cls: 'badge-warning', icon: 'lock' },
}

export default function ScenesGrid() {
  const project = useActiveProject()
  const { scenes, updateScene } = useProjectStore()
  if (!project) return null

  const projectScenes = scenes[project.id] ?? []
  if (projectScenes.length === 0) {
    return <EmptyState icon="scenes" title="No scenes yet" body="They appear here once a render has split your script into shots." />
  }

  return (
    <div className="px-8 py-6 overflow-y-auto h-full">
      <div className="grid gap-6 grid-cols-[repeat(auto-fill,minmax(240px,1fr))]">
        {projectScenes.map((scene) => (
          <SceneCard key={scene.id} scene={scene}
            onLockToggle={() =>
              updateScene(project.id, scene.id, {
                status: scene.status === 'locked' ? 'pending' : 'locked',
              })
            }
          />
        ))}
      </div>
    </div>
  )
}

function SceneCard({ scene, onLockToggle }: { scene: Scene; onLockToggle: () => void }) {
  const status = STATUS[scene.status] ?? { label: scene.status, cls: 'badge-muted' }
  const locked = scene.status === 'locked'
  const generating = scene.status === 'generating'

  return (
    <article className={`bg-bg-surface border rounded-card overflow-hidden flex flex-col ${generating ? 'border-accent' : 'border-border-subtle'}`}>
      <div className={`aspect-video grid place-items-center border-b border-border-subtle text-xs text-text-disabled ${generating ? 'shimmer' : 'bg-bg-base'}`}>
        {scene.thumbnail_path ? (
          <img src={scene.thumbnail_path} className="w-full h-full object-cover" alt="" />
        ) : scene.status === 'error' ? (
          <span className="flex flex-col items-center gap-1 text-error"><Icon name="alert" size={20} />Render failed</span>
        ) : scene.video_path ? (
          <Icon name="scenes" size={28} />
        ) : generating ? 'Rendering…' : 'No frame yet'}
      </div>

      <div className="p-3 flex flex-col gap-2 flex-1">
        <div className="flex items-center gap-2">
          <span className="flex-1 font-mono text-xs text-text-secondary">{String(scene.index + 1).padStart(2, '0')}</span>
          <span className={status.cls}>{status.icon && <Icon name={status.icon} size={12} />}{status.label}</span>
        </div>

        {scene.prompt && <p className="text-[13px] text-text-secondary line-clamp-3">{scene.prompt}</p>}
        {scene.error_message && <p className="text-xs text-error line-clamp-3" title={scene.error_message}>{scene.error_message}</p>}

        <div className="flex gap-2 mt-auto pt-1">
          <button className="btn-secondary btn-sm flex-1" onClick={onLockToggle}
            title={locked ? 'Unlock scene' : 'Lock scene (skip on re-generate)'}>
            <Icon name={locked ? 'unlock' : 'lock'} size={14} />{locked ? 'Unlock' : 'Lock'}
          </button>
          {scene.video_path && window.electronAPI && (
            <button className="btn-soft btn-sm flex-1" onClick={() => window.electronAPI?.openPath(scene.video_path!)}>
              <Icon name="play" size={14} />Play
            </button>
          )}
        </div>
      </div>
    </article>
  )
}
