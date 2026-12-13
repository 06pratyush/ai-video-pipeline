import { useState, useEffect } from 'react'
import { api, BatchItem, Template, RenderOpts } from '@/api/backend'
import { useProjectStore } from '@/stores/projectStore'
import { useModelStore } from '@/stores/modelStore'
import Icon from './Icon'
import Modal from './Modal'
import QualityChips, { QualityKey, skillQuality } from './QualityChips'

interface BatchRow {
  name: string
  topic: string
  script: string
}

export default function BatchModal({ onClose }: { onClose: () => void }) {
  const { fetchProjects } = useProjectStore()
  const { skills } = useModelStore()
  const [templates, setTemplates]   = useState<Template[]>([])
  const [templateId, setTemplateId] = useState<string>('')
  const [rows, setRows]             = useState<BatchRow[]>([
    { name: '', topic: '', script: '' },
  ])
  const [opts, setOpts] = useState<RenderOpts>({
    subtitles: false, music: false, interpolation: false, upscaling: false,
    // Batched renders stay on this machine and let the backend pick a keyframe engine.
    consistency: null, compute: 'local',
  })
  const [submitting, setSubmitting] = useState(false)
  const [error, setError]           = useState('')

  useEffect(() => {
    api.templates.list().then(setTemplates).catch(() => {})
  }, [])

  const updateRow = (i: number, patch: Partial<BatchRow>) =>
    setRows((rs) => rs.map((r, idx) => (idx === i ? { ...r, ...patch } : r)))
  const addRow = () => setRows((rs) => [...rs, { name: '', topic: '', script: '' }])
  const delRow = (i: number) => setRows((rs) => rs.filter((_, idx) => idx !== i))

  const validRows = rows.filter((r) => r.name.trim() && r.topic.trim() && r.script.trim())

  const submit = async () => {
    if (validRows.length === 0) {
      setError('Add at least one complete row.')
      return
    }
    setSubmitting(true)
    setError('')
    try {
      const items: BatchItem[] = validRows.map((r) => ({
        name: r.name.trim(),
        topic: r.topic.trim().replace(/\s+/g, '-').toLowerCase(),
        script: r.script.trim(),
      }))
      await api.batch.create(items, {
        template_id: templateId || undefined,
        render_opts: opts,
      })
      await fetchProjects()
      onClose()
    } catch (e) {
      setError(String(e))
      setSubmitting(false)
    }
  }

  const pickTemplate = (id: string) => {
    setTemplateId(id)
    const t = templates.find((x) => x.id === id)
    setOpts((o) => ({
      ...o,
      ...skillQuality(skills.find((s) => s.id === t?.skill_id)),
      ...(t?.render_opts ? {
        subtitles: t.render_opts.subtitles, music: t.render_opts.music,
        interpolation: t.render_opts.interpolation, upscaling: t.render_opts.upscaling,
      } : {}),
    }))
  }

  const toggle = (key: QualityKey) =>
    setOpts((o) => ({ ...o, [key]: !o[key] }))

  return (
    <Modal title="Batch" subtitle="Queue several projects to render one after another" width="max-w-3xl" onClose={onClose}
      footer={<>
        <button className="btn-ghost" onClick={onClose}>Cancel</button>
        <button className="btn-primary" disabled={submitting || validRows.length === 0} onClick={submit}>
          {submitting ? 'Queuing…' : `Queue ${validRows.length} project${validRows.length === 1 ? '' : 's'}`}
        </button>
      </>}>
      <div className="flex flex-col gap-5">
        {templates.length > 0 && (
          <label className="field-label flex flex-col gap-1">Template (optional)
            <select className="input" value={templateId} onChange={(e) => pickTemplate(e.target.value)}>
              <option value="">None, use defaults</option>
              {templates.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
          </label>
        )}

        <div>
          <div className="flex items-center justify-between mb-2">
            <span className="field-label">Projects ({validRows.length} of {rows.length} ready)</span>
            <button className="btn-ghost btn-sm" onClick={addRow}><Icon name="plus" size={14} />Add row</button>
          </div>
          <div className="flex flex-col gap-2">
            {rows.map((row, i) => (
              <div key={i} className="grid grid-cols-[1fr_1fr_2fr_auto] gap-2 items-start">
                <input className="input" placeholder="Name" aria-label={`Name of project ${i + 1}`} value={row.name}
                  onChange={(e) => updateRow(i, { name: e.target.value })} />
                <input className="input" placeholder="topic-slug" aria-label={`Topic of project ${i + 1}`} value={row.topic}
                  onChange={(e) => updateRow(i, { topic: e.target.value.replace(/\s+/g, '-').toLowerCase() })} />
                <textarea className="input h-16 resize-none" placeholder="Script narration…" aria-label={`Script of project ${i + 1}`}
                  value={row.script} onChange={(e) => updateRow(i, { script: e.target.value })} />
                <button className="icon-btn icon-btn-danger mt-0.5" aria-label={`Remove row ${i + 1}`}
                  onClick={() => delRow(i)} disabled={rows.length === 1}><Icon name="close" /></button>
              </div>
            ))}
          </div>
        </div>

        <QualityChips label="Quality, for every project" opts={opts} onToggle={toggle} />
        {error && <p role="alert" className="text-xs text-error">{error}</p>}
      </div>
    </Modal>
  )
}
