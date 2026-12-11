import { useEffect, useState } from 'react'
import { useActiveProject } from '@/stores/projectStore'
import { useQueueStore } from '@/stores/queueStore'
import { useModelStore } from '@/stores/modelStore'
import { api, ComputeBackend, RenderOpts } from '@/api/backend'
import Icon, { IconName } from './Icon'
import { stageLabel } from './ProjectHeader'
import { alertDialog, confirmDialog, promptDialog } from './dialogs'

export default function RenderPanel() {
  const project    = useActiveProject()
  const { skills } = useModelStore()
  const { startGeneration, progress, warnings } = useQueueStore()

  const activeSkill = skills.find((s) => s.id === project?.skill_id) ?? null

  // Quality settings — defaults pulled from skill, overridable
  const [opts, setOpts] = useState<RenderOpts>(() => ({
    subtitles:    activeSkill?.subtitles    ?? false,
    music:        !!(activeSkill?.music_mood),
    interpolation: false,
    upscaling:    false,
    consistency:  null,
    compute:      'local',
  }))

  // Where the GPU work runs. Local is always available; Remote exists only when the user
  // has written app/config/remote.json, and when they have not we show it disabled with
  // the backend's own reason rather than hiding it — "why can't I use my GPU box?" should
  // be answerable from this panel.
  const [backends, setBackends] = useState<ComputeBackend[] | null>(null)
  useEffect(() => {
    let live = true
    api.generation.compute()
      .then((r) => { if (live) setBackends(r.backends) })
      .catch(() => { if (live) setBackends(null) })
    return () => { live = false }
  }, [])
  const remote = backends?.find((b) => b.kind === 'remote')
  const local  = backends?.find((b) => b.kind === 'local')

  if (!project) return null

  const prog      = progress[project.id]
  // Warnings outlive the stage that raised them: a cast problem is reported while the
  // keyframes are drawn, but it is the finished film it explains, so it stays on screen
  // after the run as well.
  const warns     = warnings[project.id] || []
  const isRunning = project.status === 'running' || project.status === 'queued'
  const isDone    = project.status === 'done'
  const isError   = project.status === 'error'

  // Only the boolean options are toggles; `compute` and `consistency` are choices.
  const toggle = (key: 'subtitles' | 'music' | 'interpolation' | 'upscaling') =>
    setOpts((o) => ({ ...o, [key]: !o[key] }))

  const handleSaveTemplate = async () => {
    const name = (await promptDialog('Save as template', 'Template name', `${project.name} template`))?.trim()
    if (!name) return
    const description = await promptDialog('Describe the template', 'Description (optional)')
    if (description === null) return
    const includeScript = await confirmDialog('Include the script?',
      'The current script can be kept as a starter, or the template can begin blank.',
      { confirm: 'Include script', cancel: 'Start blank' })
    try {
      await api.templates.fromProject(project.id, {
        name,
        description: description.trim() || undefined,
        include_script: includeScript,
        render_opts: opts,
      })
      alertDialog('Template saved', `"${name}" is now in Templates.`)
    } catch (e) {
      alertDialog('The template was not saved', String(e))
    }
  }

  const handleGenerate = () => startGeneration(project.id, opts)
      .catch((e) => alertDialog('The render did not start', String(e)))
  const hasScript = !!project.script?.trim()
  const pct = prog ? Math.round(prog.progress * 100) : 0

  return (
    <div className="px-8 py-6 overflow-y-auto h-full flex flex-col gap-6">

      {/* The hero: what state the film is in, and the one thing to do about it. */}
      <section aria-label="Render" className="relative overflow-hidden rounded-hero p-7 shrink-0" style={{ background: 'var(--hero)' }}>
        <div aria-hidden="true" className="absolute -right-16 -top-32 w-[420px] h-[420px] rounded-full"
          style={{ border: '28px solid rgba(255,255,255,.14)', transform: 'rotate(-24deg) scaleX(1.5)' }} />
        <div className="relative max-w-[62%]">
          <h2 className="text-xl font-semibold">
            {isRunning ? (prog ? stageLabel(prog.stage) : 'Waiting in the queue')
              : isDone ? 'Your film is ready'
              : isError ? 'The last render failed'
              : 'Ready when you are'}
          </h2>
          <p className="mt-1 text-text-secondary break-words">
            {isRunning ? prog?.message || 'It starts when the current job finishes.'
              : isError ? prog?.message || 'Check the backend logs for details.'
              : !hasScript ? 'Write a script on the Script tab first.'
              : `${project.num_scenes} scenes, drawn, voiced and cut on ${opts.compute === 'remote' ? 'your remote GPU' : 'this computer'}.`}
          </p>
          {isRunning && prog && (
            <div className="flex items-center gap-3 mt-4">
              <div className="flex-1 h-2 rounded-full bg-white/40 overflow-hidden">
                <div className="h-full rounded-full transition-all duration-500 bg-accent" style={{ width: `${pct}%` }} />
              </div>
              <span className="font-mono tabular-nums font-medium">{pct}%</span>
            </div>
          )}
          {!isRunning && (
            <div className="flex flex-wrap gap-2 mt-5">
              <button className="btn-featured" disabled={!hasScript} onClick={handleGenerate}>
                <Icon name="ai" />{isDone ? 'Generate again' : 'Generate video'}
              </button>
              {isDone && project.final_path && (
                <>
                  <a href={`http://localhost:7860/projects/${project.id}/download`} className="btn-secondary !h-11" download>
                    <Icon name="download" />Download MP4
                  </a>
                  {window.electronAPI && (
                    <button className="btn-secondary !h-11" onClick={() => window.electronAPI!.showInFolder(project.final_path!)}>
                      <Icon name="folder" />Show in folder
                    </button>
                  )}
                </>
              )}
            </div>
          )}
        </div>
      </section>

      {warns.length > 0 && (
        <section className="rounded-card p-4 bg-warning-soft border border-warning/30 flex gap-3">
          <Icon name="alert" size={18} className="text-warning mt-0.5" />
          <div>
            <h3 className="card-title">
              {warns.length === 1 ? 'A scene may be missing a character' : 'Some scenes may be missing characters'}
            </h3>
            <ul className="list-disc pl-4 mt-1 text-[13px] text-text-secondary">
              {warns.map((w, i) => <li key={i}>{w.replace(/^\s*WARNING:\s*/, '')}</li>)}
            </ul>
            <p className="text-[13px] text-text-secondary mt-2">
              The render still finished. Cast the character on the Cast tab so its reference
              sheet is used, and that scene will stop inventing one.
            </p>
          </div>
        </section>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_340px] gap-6 items-start">
        <div className="flex flex-col gap-4">
          {!isRunning && (
            <>
              <fieldset className="card flex flex-col gap-4">
                <legend className="sr-only">Quality</legend>
                <h3 className="card-title">Quality</h3>
                <QualityToggle icon="script" label="Subtitles"
                  description="Written by Whisper and burned into the video"
                  badge={activeSkill?.subtitles ? 'from skill' : undefined}
                  value={opts.subtitles} onChange={() => toggle('subtitles')} />
                <QualityToggle icon="music" label="Background music"
                  description={activeSkill?.music_mood
                    ? `Generated score, mood: ${activeSkill.music_mood.replace(/_/g, ' ')}`
                    : 'A generated score that fits the mood'}
                  badge={activeSkill?.music_mood ? 'from skill' : undefined}
                  value={opts.music} onChange={() => toggle('music')} />
                <QualityToggle icon="time" label="Frame interpolation"
                  description="Smooth to 30 fps. Adds about 30% render time"
                  value={opts.interpolation} onChange={() => toggle('interpolation')} />
                <QualityToggle icon="resolution" label="Upscaling"
                  description="2× to 1080p. Adds about 20% render time"
                  value={opts.upscaling} onChange={() => toggle('upscaling')} />
              </fieldset>

              <div role="radiogroup" aria-label="Where it runs" className="card flex flex-col gap-3">
                <h3 className="card-title">Where it runs</h3>
                <ComputeChoice
                  label="This computer"
                  description={local?.url ? `ComfyUI on ${local.url}` : 'Your own GPU. Nothing leaves this machine'}
                  badge="default"
                  selected={opts.compute === 'local'}
                  onSelect={() => setOpts((o) => ({ ...o, compute: 'local' }))}
                />
                <ComputeChoice
                  label={remote?.label ?? 'Remote ComfyUI'}
                  description={
                    remote?.available
                      ? `${remote.url}. Prompts and images leave this computer`
                      : (remote?.reason ?? 'Checking…')
                  }
                  disabled={!remote?.available}
                  selected={opts.compute === 'remote'}
                  onSelect={() => setOpts((o) => ({ ...o, compute: 'remote' }))}
                />
                {!remote?.available && (
                  <p className="text-xs text-text-secondary">
                    To enable it, copy <code className="font-mono">app/config/remote.example.json</code> to{' '}
                    <code className="font-mono">remote.json</code>. An SSH local forward is the supported route.
                  </p>
                )}
              </div>
            </>
          )}
          {isRunning && (
            <div className="card text-text-secondary">
              Settings are locked while this renders. You can keep working on other projects.
            </div>
          )}
        </div>

        <section aria-label="Summary" className="card flex flex-col gap-2 text-[13px]">
          <h3 className="card-title mb-1">Summary</h3>
          <Row label="Topic"  value={project.topic} />
          <Row label="Voice"  value={project.voice} />
          <Row label="Scenes" value={String(project.num_scenes)} />
          <Row label="Skill"  value={activeSkill?.name ?? project.skill_id ?? 'None'} />
          {project.audio_duration ? <Row label="Audio" value={`${project.audio_duration.toFixed(1)}s`} /> : null}
          <button className="btn-secondary btn-sm mt-3" onClick={handleSaveTemplate}>
            <Icon name="templates" size={14} />Save as template
          </button>
        </section>
      </div>
    </div>
  )
}

function ComputeChoice({
  label, description, badge, selected, disabled, onSelect,
}: {
  label: string
  description: string
  badge?: string
  selected: boolean
  disabled?: boolean
  onSelect: () => void
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      disabled={disabled}
      onClick={onSelect}
      className={`flex items-start gap-3 text-left p-3 rounded-lg border transition-colors
        ${selected ? 'border-accent bg-accent-soft' : 'border-border-subtle enabled:hover:border-border-base'}
        disabled:opacity-60 disabled:cursor-not-allowed`}
    >
      <span className={`mt-0.5 w-4 h-4 rounded-full border-2 shrink-0 grid place-items-center
        ${selected ? 'border-accent' : 'border-border-strong'}`}>
        {selected && <span className="w-2 h-2 rounded-full bg-accent" />}
      </span>
      <span className="flex-1 min-w-0">
        <span className="flex items-center gap-2">
          <span className="font-medium">{label}</span>
          {badge && <span className="badge-muted">{badge}</span>}
        </span>
        <span className="block text-xs text-text-secondary mt-0.5 break-words">{description}</span>
      </span>
    </button>
  )
}

function QualityToggle({
  icon, label, description, badge, value, onChange,
}: {
  icon: IconName
  label: string
  description: string
  badge?: string
  value: boolean
  onChange: () => void
}) {
  return (
    <div className="flex items-center gap-3">
      <Icon name={icon} size={18} className="text-text-secondary" />
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2">
          <span className="font-medium">{label}</span>
          {badge && <span className="badge-info">{badge}</span>}
        </div>
        <p className="text-xs text-text-secondary">{description}</p>
      </div>
      <button type="button" role="switch" aria-checked={value} aria-label={label} onClick={onChange}
        className={`w-10 h-6 p-[3px] rounded-full transition-colors shrink-0 ${value ? 'bg-accent' : 'bg-border-strong'}`}>
        <span className={`block w-[18px] h-[18px] rounded-full bg-bg-surface shadow transition-transform ${value ? 'translate-x-4' : ''}`} />
      </button>
    </div>
  )
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-text-secondary">{label}</span>
      <span className="font-medium truncate">{value}</span>
    </div>
  )
}
