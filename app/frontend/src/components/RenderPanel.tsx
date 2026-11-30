import { useEffect, useState } from 'react'
import { useActiveProject } from '@/stores/projectStore'
import { useQueueStore } from '@/stores/queueStore'
import { useModelStore } from '@/stores/modelStore'
import { api, ComputeBackend, RenderOpts } from '@/api/backend'

export default function RenderPanel({ onOpenVersions }: { onOpenVersions?: () => void } = {}) {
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

  if (!project) {
    return (
      <div className="flex items-center justify-center h-full text-text-disabled text-sm">
        No project selected.
      </div>
    )
  }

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
    if (!project) return
    const name = prompt('Template name:', `${project.name} template`)
    if (!name) return
    const description = prompt('Description (optional):') || undefined
    const includeScript = confirm('Include the current script as a starter? (Cancel = template starts blank)')
    try {
      await api.templates.fromProject(project.id, {
        name,
        description,
        include_script: includeScript,
        render_opts: opts,
      })
      alert('Template saved.')
    } catch (e) {
      alert('Save failed: ' + e)
    }
  }

  const handleGenerate = () => startGeneration(project.id, opts)

  return (
    <div className="flex flex-col gap-5 p-5 overflow-y-auto h-full">

      {/* Generation progress */}
      {isRunning && prog && (
        <div className="card">
          <div className="flex items-center justify-between mb-2">
            <span className="text-sm font-medium text-text-primary capitalize">
              {prog.stage.replace(/_/g, ' ')}
            </span>
            <span className="text-xs text-text-muted">{Math.round(prog.progress * 100)}%</span>
          </div>
          <div className="w-full bg-bg-muted rounded-full h-1.5 mb-2">
            <div
              className="bg-accent h-1.5 rounded-full transition-all duration-500"
              style={{ width: `${prog.progress * 100}%` }}
            />
          </div>
          <p className="text-xs text-text-muted">{prog.message}</p>
        </div>
      )}

      {warns.length > 0 && (
        <div className="card border border-amber-500/40">
          <p className="text-sm font-medium text-text-primary mb-1">
            {warns.length === 1 ? 'A scene may be missing a character' : 'Some scenes may be missing characters'}
          </p>
          <ul className="list-disc pl-4 space-y-1">
            {warns.map((w, i) => (
              <li key={i} className="text-xs text-text-muted">{w.replace(/^\s*WARNING:\s*/, '')}</li>
            ))}
          </ul>
          <p className="text-xs text-text-muted mt-2">
            The render still finished. Cast the character on the Cast tab so its reference
            sheet is used, and that scene will stop inventing one.
          </p>
        </div>
      )}

      {/* Success */}
      {isDone && project.final_path && (
        <div className="card flex flex-col gap-3">
          <div className="flex items-center gap-2">
            <span className="text-success">✓</span>
            <span className="text-sm font-medium text-text-primary">Generation complete</span>
          </div>
          <div className="flex gap-2">
            <a
              href={`http://localhost:7860/projects/${project.id}/download`}
              className="btn-primary text-sm flex-1 text-center"
              download
            >
              ⬇ Download MP4
            </a>
            <button
              className="btn-ghost text-sm"
              onClick={() =>
                (window as Window & typeof globalThis & { electronAPI?: { showInFolder: (p: string) => void } })
                  .electronAPI?.showInFolder(project.final_path!)
              }
            >
              Show in folder
            </button>
          </div>
        </div>
      )}

      {/* Error */}
      {isError && (
        <div className="card border-error/30">
          <div className="flex items-center gap-2 mb-1">
            <span className="text-error">✗</span>
            <span className="text-sm font-medium text-error">Generation failed</span>
          </div>
          <p className="text-xs text-text-muted">{prog?.message || 'Check the backend logs for details.'}</p>
        </div>
      )}

      {/* Where the GPU work runs */}
      {!isRunning && (
        <div className="card">
          <h3 className="text-xs font-medium text-text-secondary uppercase tracking-wider mb-3">
            Where It Runs
          </h3>
          <div className="flex flex-col gap-2">
            <ComputeChoice
              label="This computer"
              description={local?.url ? `ComfyUI on ${local.url}` : 'Your own GPU · nothing leaves this machine'}
              badge="default"
              selected={opts.compute === 'local'}
              onSelect={() => setOpts((o) => ({ ...o, compute: 'local' }))}
            />
            <ComputeChoice
              label={remote?.label ?? 'Remote ComfyUI'}
              description={
                remote?.available
                  ? `${remote.url} · prompts and images leave this computer`
                  : (remote?.reason ?? 'Checking…')
              }
              disabled={!remote?.available}
              selected={opts.compute === 'remote'}
              onSelect={() => setOpts((o) => ({ ...o, compute: 'remote' }))}
            />
          </div>
          {!remote?.available && (
            <p className="text-xs text-text-disabled mt-2">
              To enable it, copy <code>app/config/remote.example.json</code> to{' '}
              <code>remote.json</code>. An SSH local forward is the supported route.
            </p>
          )}
        </div>
      )}

      {/* Quality settings */}
      {!isRunning && (
        <div className="card">
          <h3 className="text-xs font-medium text-text-secondary uppercase tracking-wider mb-3">
            Quality Settings
          </h3>
          <div className="flex flex-col gap-3">
            <QualityToggle
              label="Subtitles"
              description="Auto-generate via Whisper and burn into video"
              badge={activeSkill?.subtitles ? 'skill' : undefined}
              value={opts.subtitles}
              onChange={() => toggle('subtitles')}
            />
            <QualityToggle
              label="Background Music"
              description={activeSkill?.music_mood
                ? `MusicGen · mood: ${activeSkill.music_mood.replace(/_/g, ' ')}`
                : 'Generate AI soundtrack matching the skill mood'
              }
              badge={activeSkill?.music_mood ? 'skill' : undefined}
              value={opts.music}
              onChange={() => toggle('music')}
            />
            <QualityToggle
              label="Frame Interpolation"
              description="Smooth to 30fps via minterpolate · adds ~30% render time"
              value={opts.interpolation}
              onChange={() => toggle('interpolation')}
            />
            <QualityToggle
              label="Upscaling"
              description="2× upscale to 1080p via super2xbr · adds ~20% render time"
              value={opts.upscaling}
              onChange={() => toggle('upscaling')}
            />
          </div>
        </div>
      )}

      {/* Project summary */}
      <div className="card">
        <h3 className="text-xs font-medium text-text-secondary uppercase tracking-wider mb-3">
          Project Summary
        </h3>
        <div className="flex flex-col gap-2 text-sm">
          <Row label="Topic"  value={project.topic} />
          <Row label="Voice"  value={project.voice} />
          <Row label="Scenes" value={String(project.num_scenes)} />
          <Row label="Skill"  value={project.skill_id ?? 'None'} />
          {project.audio_duration && (
            <Row label="Audio" value={`${project.audio_duration.toFixed(1)}s`} />
          )}
          <Row label="Status" value={project.status} />
        </div>
        <div className="flex gap-2 mt-4 pt-3 border-t border-border-subtle">
          <button
            className="flex-1 text-xs py-1.5 text-text-muted hover:text-text-primary border border-border-subtle hover:border-border-base rounded transition-colors"
            onClick={handleSaveTemplate}
          >
            Save as Template
          </button>
          {onOpenVersions && (
            <button
              className="flex-1 text-xs py-1.5 text-text-muted hover:text-text-primary border border-border-subtle hover:border-border-base rounded transition-colors"
              onClick={onOpenVersions}
            >
              Version History
            </button>
          )}
        </div>
      </div>

      {/* Generate button */}
      {!isRunning && (
        <div className="mt-auto">
          <button
            className={`btn-primary w-full py-3 text-sm font-semibold
              ${!project.script?.trim() ? 'opacity-50 cursor-not-allowed' : ''}`}
            disabled={!project.script?.trim() || isRunning}
            onClick={handleGenerate}
          >
            {isDone ? '↺ Re-generate' : '▶ Generate Video'}
          </button>
          {!project.script?.trim() && (
            <p className="text-xs text-text-muted text-center mt-2">
              Add a script in the Script tab first.
            </p>
          )}
        </div>
      )}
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
      aria-disabled={disabled ? 'true' : 'false'}
      disabled={disabled}
      onClick={onSelect}
      className={`flex items-start gap-3 text-left p-2.5 rounded border transition-colors
        ${selected
          ? 'border-accent bg-accent/10'
          : 'border-border-subtle hover:border-border-base'}
        ${disabled ? 'opacity-50 cursor-not-allowed hover:border-border-subtle' : ''}`}
    >
      <span
        className={`mt-0.5 w-3.5 h-3.5 rounded-full border shrink-0 flex items-center justify-center
          ${selected ? 'border-accent' : 'border-border-base'}`}
      >
        {selected && <span className="w-1.5 h-1.5 rounded-full bg-accent" />}
      </span>
      <span className="flex-1 min-w-0">
        <span className="flex items-center gap-1.5">
          <span className="text-sm text-text-primary">{label}</span>
          {badge && (
            <span className="text-xs text-accent/70 border border-accent/30 px-1 rounded">
              {badge}
            </span>
          )}
        </span>
        <span className="block text-xs text-text-muted mt-0.5 break-words">{description}</span>
      </span>
    </button>
  )
}

function QualityToggle({
  label, description, badge, value, onChange,
}: {
  label: string
  description: string
  badge?: string
  value: boolean
  onChange: () => void
}) {
  return (
    <div className="flex items-start gap-3">
      <button
        onClick={onChange}
        className={`mt-0.5 w-9 h-5 rounded-full transition-colors shrink-0
          ${value ? 'bg-accent' : 'bg-bg-muted border border-border-subtle'}`}
        role="switch"
        aria-checked={value}
      >
        <span
          className={`block w-3.5 h-3.5 rounded-full bg-white shadow transition-transform mx-0.5
            ${value ? 'translate-x-4' : 'translate-x-0'}`}
        />
      </button>
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-1.5">
          <span className="text-sm text-text-primary">{label}</span>
          {badge && (
            <span className="text-xs text-accent/70 border border-accent/30 px-1 rounded">
              {badge}
            </span>
          )}
        </div>
        <p className="text-xs text-text-muted mt-0.5">{description}</p>
      </div>
    </div>
  )
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between">
      <span className="text-text-muted">{label}</span>
      <span className="text-text-secondary">{value}</span>
    </div>
  )
}
