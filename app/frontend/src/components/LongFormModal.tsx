import { useEffect, useState } from 'react'
import { api, LongFormPreview, RenderOpts } from '@/api/backend'
import { useProjectStore } from '@/stores/projectStore'
import { useModelStore } from '@/stores/modelStore'
import Modal from './Modal'
import QualityChips, { QualityKey, skillQuality } from './QualityChips'

const VOICES = [
  'af_sarah', 'af_bella', 'af_heart', 'af_nicole',
  'am_adam', 'am_michael', 'bf_emma', 'bm_george',
]

export default function LongFormModal({ onClose }: { onClose: () => void }) {
  const { fetchProjects } = useProjectStore()
  const { skills } = useModelStore()

  const [baseName, setBaseName]       = useState('')
  const [topic, setTopic]             = useState('')
  const [script, setScript]           = useState('')
  const [voice, setVoice]             = useState('af_sarah')
  const [skillId, setSkillId]         = useState<string>('')
  const [chunkWords, setChunkWords]   = useState(180)
  const [preview, setPreview]         = useState<LongFormPreview | null>(null)
  const [opts, setOpts]               = useState<RenderOpts>({
    subtitles: false, music: false, interpolation: false, upscaling: false,
    consistency: null, compute: 'local',
  })
  const [submitting, setSubmitting]   = useState(false)
  const [error, setError]             = useState('')

  // Debounced preview
  useEffect(() => {
    if (!script.trim()) { setPreview(null); return }
    const t = setTimeout(() => {
      api.longform.preview(script, chunkWords)
        .then(setPreview)
        .catch(() => setPreview(null))
    }, 400)
    return () => clearTimeout(t)
  }, [script, chunkWords])

  // The chips show what will happen, so they start from what the skill asks for.
  const pickSkill = (id: string) => {
    setSkillId(id)
    setOpts((o) => ({ ...o, ...skillQuality(skills.find((s) => s.id === id)) }))
  }

  const toggle = (key: QualityKey) =>
    setOpts((o) => ({ ...o, [key]: !o[key] }))

  const handleSubmit = async () => {
    if (!baseName.trim() || !topic.trim() || !script.trim()) {
      setError('Name, topic, and script are required.')
      return
    }
    setSubmitting(true)
    setError('')
    try {
      await api.longform.create({
        base_name:  baseName.trim(),
        topic:      topic.trim().replace(/\s+/g, '-').toLowerCase(),
        script:     script.trim(),
        voice,
        skill_id:   skillId || null,
        chunk_words: chunkWords,
        render_opts: opts,
      })
      await fetchProjects()
      onClose()
    } catch (e) {
      setError(String(e))
      setSubmitting(false)
    }
  }

  return (
    <Modal title="Long-form" subtitle="Split a long script into several projects, rendered in sequence" width="max-w-3xl" onClose={onClose}
      footer={<>
        <button className="btn-ghost" onClick={onClose}>Cancel</button>
        <button className="btn-primary" disabled={submitting || !preview || preview.chunks.length === 0} onClick={handleSubmit}>
          {submitting
            ? 'Queuing…'
            : `Queue ${preview?.total_chunks ?? 0} sub-project${preview?.total_chunks === 1 ? '' : 's'}`}
        </button>
      </>}>
      <div className="flex flex-col gap-4">
        <div className="grid grid-cols-2 gap-4">
          <label className="field-label flex flex-col gap-1">Base name
            <input className="input" placeholder="My long-form series" value={baseName}
              onChange={(e) => setBaseName(e.target.value)} autoFocus />
          </label>
          <label className="field-label flex flex-col gap-1">Topic slug
            <input className="input" placeholder="my-series" value={topic}
              onChange={(e) => setTopic(e.target.value.replace(/\s+/g, '-').toLowerCase())} />
          </label>
        </div>

        <label className="field-label flex flex-col gap-1">
          <span>Script <span className="font-mono font-normal">({script.split(/\s+/).filter(Boolean).length} words)</span></span>
          <textarea className="input h-40 resize-none !text-[15px] leading-[1.7]"
            placeholder="Paste your long narration here. Aim for 3 to 30 minutes. It is split at sentence ends into parts of about a minute each."
            value={script} onChange={(e) => setScript(e.target.value)} />
        </label>

        {preview && preview.chunks.length > 0 && (
          <div className="card text-xs">
            <div className="flex items-center justify-between mb-2">
              <span className="card-title">Splits into {preview.total_chunks} part{preview.total_chunks === 1 ? '' : 's'}</span>
              <span className="font-mono text-text-secondary">~{Math.round(preview.total_est_seconds)}s total</span>
            </div>
            <div className="flex flex-col gap-1.5">
              {preview.chunks.slice(0, 6).map((c) => (
                <div key={c.index} className="flex items-center gap-3">
                  <span className="font-mono text-text-disabled">{String(c.index + 1).padStart(2, '0')}</span>
                  <span className="text-text-secondary flex-1 truncate">{c.script.slice(0, 80)}…</span>
                  <span className="font-mono text-text-disabled">{Math.round(c.est_duration_sec)}s</span>
                  <span className="text-text-disabled">{c.num_scenes} scenes</span>
                </div>
              ))}
              {preview.chunks.length > 6 && (
                <div className="text-text-secondary text-center pt-1">and {preview.chunks.length - 6} more</div>
              )}
            </div>
          </div>
        )}

        <div className="grid grid-cols-3 gap-4">
          <label className="field-label flex flex-col gap-1">Voice
            <select className="input" value={voice} onChange={(e) => setVoice(e.target.value)}>
              {VOICES.map((v) => <option key={v} value={v}>{v}</option>)}
            </select>
          </label>
          <label className="field-label flex flex-col gap-1">Skill
            <select className="input" value={skillId} onChange={(e) => pickSkill(e.target.value)}>
              <option value="">None</option>
              {skills.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </label>
          <label className="field-label flex flex-col gap-1">
            <span className="flex justify-between">Part size <span className="font-mono">{chunkWords} words</span></span>
            <input type="range" min={60} max={400} step={20} value={chunkWords}
              onChange={(e) => setChunkWords(Number(e.target.value))} className="w-full h-10 accent-accent" />
          </label>
        </div>

        <QualityChips label="Quality, for every part" opts={opts} onToggle={toggle} />
        {error && <p role="alert" className="text-xs text-error">{error}</p>}
      </div>
    </Modal>
  )
}
