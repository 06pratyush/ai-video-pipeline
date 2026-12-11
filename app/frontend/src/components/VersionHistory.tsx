import { useEffect, useState } from 'react'
import { api, ProjectVersion } from '@/api/backend'
import { useActiveProject, useProjectStore } from '@/stores/projectStore'
import EmptyState from './EmptyState'
import Icon from './Icon'
import Modal from './Modal'
import { alertDialog, confirmDialog, promptDialog } from './dialogs'

export default function VersionHistory({ onClose }: { onClose: () => void }) {
  const project = useActiveProject()
  const { fetchProjects, fetchScenes } = useProjectStore()
  const [versions, setVersions] = useState<ProjectVersion[]>([])
  const [loading, setLoading]   = useState(true)
  const [busy, setBusy]         = useState<string | null>(null)
  const [expanded, setExpanded] = useState<string | null>(null)

  const load = async () => {
    if (!project) return
    setLoading(true)
    try {
      const list = await api.versions.list(project.id)
      setVersions(list)
    } catch {}
    setLoading(false)
  }
  useEffect(() => { load() }, [project?.id])

  if (!project) return null

  const handleSnapshot = async () => {
    const label = await promptDialog('Save a snapshot', 'Label (optional)')
    if (label === null) return
    setBusy('new')
    try {
      await api.versions.create(project.id, label.trim() || undefined)
      await load()
    } catch (e) { alertDialog('The snapshot was not saved', String(e)) }
    setBusy(null)
  }

  const handleRestore = async (v: ProjectVersion) => {
    if (!await confirmDialog(`Restore version ${v.version_num}?`,
      'The current scenes will be overwritten with the prompts from this snapshot.', { confirm: 'Restore' })) return
    setBusy(v.id)
    try {
      await api.versions.restore(project.id, v.id)
      await fetchProjects()
      await fetchScenes(project.id)
    } catch (e) { alertDialog('The version was not restored', String(e)) }
    setBusy(null)
  }

  const handleDelete = async (v: ProjectVersion) => {
    if (!await confirmDialog(`Delete version ${v.version_num}?`,
      'Its archived video file will be deleted too. This cannot be undone.', { confirm: 'Delete version', danger: true })) return
    try {
      await api.versions.delete(project.id, v.id)
      await load()
    } catch (e) { alertDialog('The version was not deleted', String(e)) }
  }

  return (
    <Modal title={`Version history · ${project.name}`} subtitle="A snapshot is saved after every successful render" onClose={onClose}
      actions={
        <button className="btn-primary btn-sm" disabled={busy === 'new'} onClick={handleSnapshot}>
          <Icon name="plus" size={14} />{busy === 'new' ? 'Saving…' : 'Snapshot now'}
        </button>
      }>
      {loading && <p className="text-text-secondary text-center py-8">Loading…</p>}
      {!loading && versions.length === 0 && (
        <EmptyState icon="history" title="No versions yet" body="Render the project, or take a snapshot now." />
      )}
      <div className="flex flex-col gap-2">
        {versions.map((v) => {
          const isOpen = expanded === v.id
          const scenes = v.snapshot.scenes ?? []
          return (
            <div key={v.id} className="rounded-lg bg-bg-surface border border-border-subtle">
              <div className="flex items-center gap-2 p-3">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-medium">v{v.version_num}</span>
                    {v.label && <span className="text-text-secondary truncate">{v.label}</span>}
                    {v.final_path && <span className="badge-success"><Icon name="check" size={12} />Archived</span>}
                  </div>
                  <div className="flex flex-wrap gap-x-3 text-xs text-text-secondary mt-0.5">
                    <span>{new Date(v.created_at).toLocaleString()}</span>
                    {v.duration && <span>{v.duration}s</span>}
                    <span>{scenes.length} scenes</span>
                    {v.snapshot.skill_id && <span>{v.snapshot.skill_id}</span>}
                  </div>
                </div>
                <button className="btn-ghost btn-sm" aria-expanded={isOpen} onClick={() => setExpanded(isOpen ? null : v.id)}>
                  {isOpen ? 'Hide' : 'Details'}
                </button>
                <button className="btn-secondary btn-sm" disabled={busy === v.id} onClick={() => handleRestore(v)}>Restore</button>
                <button className="icon-btn icon-btn-danger" aria-label={`Delete version ${v.version_num}`} onClick={() => handleDelete(v)}>
                  <Icon name="trash" />
                </button>
              </div>
              {isOpen && (
                <div className="px-3 pb-3 pt-2 border-t border-border-subtle text-xs text-text-secondary flex flex-col gap-3">
                  {v.snapshot.script && (
                    <div>
                      <h4 className="group-label">Script</h4>
                      <p className="mt-1 leading-relaxed line-clamp-4">{v.snapshot.script}</p>
                    </div>
                  )}
                  {scenes.length > 0 && (
                    <div>
                      <h4 className="group-label">Scenes</h4>
                      <ol className="mt-1 flex flex-col gap-1 list-decimal list-inside">
                        {scenes.map((s) => <li key={s.index} className="line-clamp-2">{s.prompt}</li>)}
                      </ol>
                    </div>
                  )}
                </div>
              )}
            </div>
          )
        })}
      </div>
    </Modal>
  )
}
