import { useEffect, useState } from 'react'
import { api, Template } from '@/api/backend'
import { useProjectStore } from '@/stores/projectStore'
import EmptyState from './EmptyState'
import Icon from './Icon'
import Modal from './Modal'
import { alertDialog, confirmDialog } from './dialogs'

export default function TemplateBrowser({
  onClose,
}: {
  onClose: () => void
}) {
  const [templates, setTemplates] = useState<Template[]>([])
  const [loading, setLoading] = useState(true)
  const [applying, setApplying] = useState<string | null>(null)
  const [applyTarget, setApplyTarget] = useState<Template | null>(null)
  const { fetchProjects, setActiveProject } = useProjectStore()

  const load = async () => {
    setLoading(true)
    try {
      const items = await api.templates.list()
      setTemplates(items)
    } catch {}
    setLoading(false)
  }

  useEffect(() => { load() }, [])

  const handleDelete = async (id: string) => {
    if (!await confirmDialog('Delete this template?', 'This cannot be undone.', { confirm: 'Delete template', danger: true })) return
    await api.templates.delete(id)
    load()
  }

  return (
    <Modal title="Templates" subtitle="Reusable project configurations" onClose={onClose}>
      {loading && <p className="text-text-secondary text-center py-8">Loading…</p>}
      {!loading && templates.length === 0 && (
        <EmptyState icon="templates" title="No templates yet"
          body="Save a project's settings as a template from its Render tab." />
      )}
      <div className="flex flex-col gap-2">
        {templates.map((t) => (
          <TemplateCard
            key={t.id}
            template={t}
            onApply={() => setApplyTarget(t)}
            onDelete={() => handleDelete(t.id)}
          />
        ))}
      </div>

      {applyTarget && (
        <ApplyTemplateDialog
          template={applyTarget}
          applying={applying === applyTarget.id}
          onCancel={() => setApplyTarget(null)}
          onApply={async (projectName, topic) => {
            setApplying(applyTarget.id)
            try {
              const result = await api.templates.apply(applyTarget.id, {
                project_name: projectName,
                topic,
              })
              await fetchProjects()
              setActiveProject(result.project.id)
              setApplyTarget(null)
              onClose()
            } catch (e) {
              alertDialog('The project was not created', String(e))
            }
            setApplying(null)
          }}
        />
      )}
    </Modal>
  )
}

function TemplateCard({
  template, onApply, onDelete,
}: { template: Template; onApply: () => void; onDelete: () => void }) {
  const fxList: string[] = []
  if (template.render_opts) {
    if (template.render_opts.subtitles)     fxList.push('Subtitles')
    if (template.render_opts.music)         fxList.push('Music')
    if (template.render_opts.interpolation) fxList.push('30fps')
    if (template.render_opts.upscaling)     fxList.push('Upscale')
  }
  return (
    <div className="flex items-start gap-3 p-3 rounded-lg bg-bg-surface border border-border-subtle">
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2 mb-1">
          <span className="font-medium truncate">{template.name}</span>
          {template.use_count > 0 && <span className="text-xs text-text-secondary">used {template.use_count}×</span>}
        </div>
        {template.description && (
          <p className="text-xs text-text-secondary mb-2 line-clamp-2">{template.description}</p>
        )}
        <div className="flex flex-wrap gap-1.5">
          {template.skill_id && <span className="badge-muted"><Icon name="skill" size={12} />{template.skill_id}</span>}
          <span className="badge-muted"><Icon name="voice" size={12} />{template.voice}</span>
          <span className="badge-muted"><Icon name="scenes" size={12} />{template.num_scenes} scenes</span>
          {fxList.map((fx) => <span key={fx} className="badge-info">{fx}</span>)}
        </div>
      </div>
      <button className="btn-primary btn-sm" onClick={onApply}>Use</button>
      <button className="icon-btn icon-btn-danger" aria-label={`Delete ${template.name}`} onClick={onDelete}>
        <Icon name="trash" />
      </button>
    </div>
  )
}

function ApplyTemplateDialog({
  template, applying, onCancel, onApply,
}: {
  template: Template
  applying: boolean
  onCancel: () => void
  onApply: (name: string, topic: string) => void
}) {
  const [name, setName] = useState('')
  const [topic, setTopic] = useState('')
  const submit = () => {
    if (name.trim() && topic.trim()) onApply(name.trim(), topic.trim())
  }
  return (
    <Modal title={`Use "${template.name}"`} width="max-w-md" onClose={onCancel}
      subtitle="A new project will be created with this template's settings."
      footer={<>
        <button className="btn-ghost" onClick={onCancel}>Cancel</button>
        <button className="btn-primary" disabled={applying || !name.trim() || !topic.trim()} onClick={submit}>
          {applying ? 'Creating…' : 'Create project'}
        </button>
      </>}>
      <div className="flex flex-col gap-4">
        <label className="field-label flex flex-col gap-1">Project name
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
        </label>
        <label className="field-label flex flex-col gap-1">Topic
          <input className="input" value={topic}
            onChange={(e) => setTopic(e.target.value.replace(/\s+/g, '-').toLowerCase())} />
        </label>
      </div>
    </Modal>
  )
}
