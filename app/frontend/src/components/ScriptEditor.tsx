import { useState, useEffect, useRef } from 'react'
import { useProjectStore, useActiveProject } from '@/stores/projectStore'
import { useModelStore } from '@/stores/modelStore'
import { api } from '@/api/backend'
import Icon from './Icon'
import SkillPicker from './SkillPicker'
import { alertDialog } from './dialogs'

const VOICES = [
  { id: 'af_sarah',   label: 'Sarah — American Female' },
  { id: 'af_bella',   label: 'Bella — American Female' },
  { id: 'af_heart',   label: 'Heart — American Female' },
  { id: 'af_nicole',  label: 'Nicole — American Female' },
  { id: 'am_adam',    label: 'Adam — American Male' },
  { id: 'am_michael', label: 'Michael — American Male' },
  { id: 'bf_emma',    label: 'Emma — British Female' },
  { id: 'bm_george',  label: 'George — British Male' },
]

const PACING_LABEL: Record<string, string> = { slow: 'Slow paced', medium: 'Medium paced', fast: 'Fast paced' }

export default function ScriptEditor() {
  const project = useActiveProject()
  const { updateProject } = useProjectStore()
  const { skills } = useModelStore()

  const [script,    setScript]    = useState(project?.script    ?? '')
  const [voice,     setVoice]     = useState(project?.voice     ?? 'af_sarah')
  const [numScenes, setNumScenes] = useState(project?.num_scenes ?? 3)
  const [skillId,   setSkillId]   = useState<string | null>(project?.skill_id ?? null)
  const [saving,    setSaving]    = useState(false)
  const [dirty,     setDirty]     = useState(false)

  // What would be lost if this editor went away right now: switching tab or project
  // unmounts or resets it, and used to throw unsaved typing away without a word.
  const pending = useRef<(() => void) | null>(null)
  pending.current = project && dirty
    ? () => { updateProject(project.id, { script, voice, num_scenes: numScenes, skill_id: skillId })
        .catch((e) => alertDialog('Your changes were not saved', String(e))) }
    : null

  useEffect(() => {
    setScript(project?.script    ?? '')
    setVoice(project?.voice      ?? 'af_sarah')
    setNumScenes(project?.num_scenes ?? 3)
    setSkillId(project?.skill_id ?? null)
    setDirty(false)
  }, [project?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => () => { pending.current?.() }, [])

  const activeSkill = skills.find((s) => s.id === skillId) ?? null
  const voiceIsOverriddenBySkill = !!(activeSkill && voice === activeSkill.voice)

  const handleSkillChange = (id: string | null) => {
    setSkillId(id)
    setDirty(true)
    const skill = skills.find((s) => s.id === id)
    if (skill) setVoice(skill.voice) // auto-apply skill's voice
  }

  const handleImport = async (file: File) => {
    try {
      const created = await api.skillIO.import(JSON.parse(await file.text()))
      await useModelStore.getState().fetchSkills()
      setSkillId(created.id)
      setDirty(true)
    } catch (err) {
      alertDialog('That skill could not be imported', String(err))
    }
  }

  if (!project) return null

  const wordCount = script.trim().split(/\s+/).filter(Boolean).length
  const estDuration = Math.round(wordCount / 2.5)

  const save = async () => {
    setSaving(true)
    try {
      await updateProject(project.id, { script, voice, num_scenes: numScenes, skill_id: skillId })
      setDirty(false)
    } catch (e) {
      alertDialog('Your changes were not saved', String(e))
    }
    setSaving(false)
  }

  return (
    <div className="h-full overflow-y-auto px-8 py-6">
      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_340px] gap-6 items-start">

        {/* Script: a solid surface, never glass. 15 px at 1.7 for long reading. */}
        <section aria-label="Script" className="card !p-0 flex flex-col min-h-[420px] lg:min-h-[calc(100vh-330px)]">
          <div className="flex items-center gap-4 h-14 px-4 border-b border-border-subtle shrink-0">
            <h2 className="card-title">Script</h2>
            <span className="flex gap-3.5 font-mono text-xs text-text-secondary">
              <span className="inline-flex items-center gap-1.5"><Icon name="script" size={14} />{wordCount} words</span>
              <span className="inline-flex items-center gap-1.5"><Icon name="time" size={14} />~{estDuration}s</span>
            </span>
            <span className="ml-auto">
              {dirty ? (
                <button className="btn-primary btn-sm" onClick={save} disabled={saving}>{saving ? 'Saving…' : 'Save changes'}</button>
              ) : (
                <span className="inline-flex items-center gap-1.5 text-xs text-success"><Icon name="check" size={14} />Saved</span>
              )}
            </span>
          </div>
          <textarea
            aria-label="Script"
            className="flex-1 w-full max-w-[76ch] px-6 py-5 bg-transparent resize-none text-[15px] leading-[1.7] !outline-none placeholder:text-text-disabled"
            placeholder="Write or paste your narration here. Gemma will split it into scenes when you generate.&#10;&#10;Example: Every June, the sky over the Western Ghats turns heavy and grey. Clouds roll in from the Arabian Sea and break against the mountains."
            value={script}
            onChange={(e) => { setScript(e.target.value); setDirty(true) }}
          />
        </section>

        <div className="flex flex-col gap-4">
          <section aria-label="Style" className="card flex flex-col gap-3">
            <div className="flex items-center">
              <h2 className="card-title flex-1">Style</h2>
              {activeSkill && (
                <a href={api.skillIO.exportUrl(activeSkill.id)} download={`${activeSkill.id}.skill.json`}
                  className="text-xs font-medium text-accent hover:text-accent-hover mr-3">Export</a>
              )}
              <label className="text-xs font-medium text-accent hover:text-accent-hover cursor-pointer rounded focus-within:outline focus-within:outline-2 focus-within:outline-[rgb(var(--focus))]">
                Import
                <input type="file" accept=".json" className="sr-only"
                  onChange={(e) => {
                    const file = e.target.files?.[0]
                    if (file) handleImport(file)
                    e.target.value = ''
                  }} />
              </label>
            </div>

            <SkillPicker value={skillId} onChange={handleSkillChange} />

            {activeSkill && (
              <div className="flex flex-wrap gap-1.5">
                <span className="badge-info"><Icon name="resolution" size={12} />{activeSkill.aspect_ratio} · {activeSkill.resolution}</span>
                <span className="badge-info"><Icon name="time" size={12} />{PACING_LABEL[activeSkill.scene_pacing] ?? activeSkill.scene_pacing}</span>
                {activeSkill.subtitles && <span className="badge-info"><Icon name="script" size={12} />Captions on</span>}
                {activeSkill.post_processing.map((fx) => <span key={fx} className="badge-muted">{fx.replace(/_/g, ' ')}</span>)}
              </div>
            )}
          </section>

          <section aria-label="Voice and scenes" className="card flex flex-col gap-4">
            <label className="field-label flex flex-col gap-1">
              <span className="flex justify-between">Narrator voice
                {voiceIsOverriddenBySkill && <span className="text-accent">set by skill</span>}
              </span>
              <select className="input" value={voice} onChange={(e) => { setVoice(e.target.value); setDirty(true) }}>
                {VOICES.map((v) => <option key={v.id} value={v.id}>{v.label}</option>)}
              </select>
            </label>

            <label className="field-label flex flex-col gap-1">
              <span className="flex justify-between">Scenes <span className="font-mono text-text-primary">{numScenes}</span></span>
              <input type="range" min={1} max={8} step={1} value={numScenes} className="w-full accent-accent"
                onChange={(e) => { setNumScenes(Number(e.target.value)); setDirty(true) }} />
              <span className="flex justify-between font-normal" aria-hidden="true"><span>1</span><span>8</span></span>
            </label>
          </section>
        </div>
      </div>
    </div>
  )
}
