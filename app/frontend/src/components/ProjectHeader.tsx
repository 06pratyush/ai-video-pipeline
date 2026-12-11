import { useActiveProject, useProjectStore } from '@/stores/projectStore'
import { useModelStore } from '@/stores/modelStore'
import { useQueueStore } from '@/stores/queueStore'
import Icon, { IconName } from './Icon'

export type Tab = 'script' | 'scenes' | 'cast' | 'render'
export const TABS: Tab[] = ['script', 'scenes', 'cast', 'render']

// In the order generation_queue actually runs them: the voice is recorded before the
// pictures, because the scenes are timed to it.
const STAGES: { label: string; icon: IconName; about: string; keys: string[] }[] = [
  { label: 'Script',   icon: 'script',   about: 'Gemma refines the narration', keys: ['refining'] },
  { label: 'Prompts',  icon: 'ai',       about: 'Gemma writes scene prompts',  keys: ['prompts'] },
  { label: 'Voice',    icon: 'voice',    about: 'Kokoro reads the narration',  keys: ['audio'] },
  { label: 'Frames',   icon: 'frames',   about: 'The first frames are drawn',  keys: ['refs', 'keyframes', 'scene'] },
  { label: 'Motion',   icon: 'scenes',   about: 'Wan2.2 animates the frames',  keys: ['clips', 'smooth'] },
  { label: 'Music',    icon: 'music',    about: 'ACE-Step writes the score',   keys: ['music'] },
  { label: 'Assemble', icon: 'assemble', about: 'FFmpeg cuts the film',        keys: ['merging', 'edit'] },
]

/** A backend stage name as a person would say it. */
export function stageLabel(stage: string): string {
  const key = stage.replace(/_\d+$/, '')
  return STAGES.find((s) => s.keys.includes(key))?.label ?? stage.replace(/_/g, ' ')
}

export default function ProjectHeader({ tab, onTab, onOpenVersions }: {
  tab: Tab; onTab: (t: Tab) => void; onOpenVersions: () => void
}) {
  const project = useActiveProject()!
  const { scenes } = useProjectStore()
  const skill = useModelStore((s) => s.skills).find((s) => s.id === project.skill_id)
  const live = useQueueStore((s) => s.progress[project.id])
  const running = project.status === 'running' || project.status === 'queued'

  const counts: Partial<Record<Tab, number>> = {
    scenes: scenes[project.id]?.length ?? 0,
    cast: Object.keys(project.characters ?? {}).length,
  }

  return (
    <div className="px-8 pt-6 flex flex-col gap-4 shrink-0">
      <div className="flex items-start gap-4">
        <div className="flex-1 min-w-0">
          <h1 className="text-[28px] leading-tight font-semibold tracking-[-0.01em] truncate">{project.name}</h1>
          <div className="mt-2 flex flex-wrap gap-4 text-[13px] text-text-secondary">
            <Fact icon="file" tip="Topic" value={project.topic} />
            {skill && <Fact icon="skill" tip="Skill" value={skill.name} />}
            {skill && <Fact icon={skill.aspect_ratio === '9:16' ? 'portrait' : 'landscape'} tip="Aspect ratio" value={skill.aspect_ratio} />}
            {skill && <Fact icon="resolution" tip="Resolution" value={skill.resolution} />}
            <Fact icon="scenes" tip="Scenes planned" value={String(project.num_scenes)} />
            {project.audio_duration ? <Fact icon="time" tip="Narration length" value={`${project.audio_duration.toFixed(1)} s`} /> : null}
          </div>
        </div>
        <button className="btn-secondary tip tip-r w-10 !px-0" data-tip="Version history" aria-label="Version history" onClick={onOpenVersions}>
          <Icon name="history" size={18} />
        </button>
        {tab !== 'render' && (
          <button className="btn-featured" onClick={() => onTab('render')}>
            <Icon name="ai" />{running ? 'See progress' : 'Go to render'}
          </button>
        )}
      </div>

      {running && <StageTracker stage={live?.stage} />}

      <div role="tablist" aria-label="Project sections" className="flex gap-1 border-b border-border-subtle">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => onTab(t)}
            className={`flex items-center gap-1.5 h-10 px-4 -mb-px text-sm capitalize border-b-2 transition-colors
              ${tab === t
                ? 'border-accent text-text-primary font-medium'
                : 'border-transparent text-text-secondary hover:text-text-primary'}`}>
            {t}
            {counts[t] !== undefined && <span className="text-xs font-normal text-text-disabled">{counts[t]}</span>}
          </button>
        ))}
      </div>
    </div>
  )
}

function Fact({ icon, tip, value }: { icon: IconName; tip: string; value: string }) {
  return (
    <span className="tip tip-l inline-flex items-center gap-1.5" data-tip={`${tip} · ${value}`} aria-label={`${tip}: ${value}`}>
      <Icon name={icon} size={14} /><span className="truncate max-w-[200px]">{value}</span>
    </span>
  )
}

function StageTracker({ stage }: { stage?: string }) {
  const key = stage?.replace(/_\d+$/, '') ?? ''
  const at = STAGES.findIndex((s) => s.keys.includes(key))
  return (
    <ol aria-label="Pipeline progress" className="flex flex-wrap items-center gap-1.5">
      {STAGES.map((s, i) => {
        const done = i < at, now = i === at
        const tip = `Stage ${i + 1} of ${STAGES.length} · ${s.label} · ${s.about}`
        return (
          <li key={s.label} className="flex items-center gap-1.5" aria-current={now ? 'step' : undefined}>
            {i > 0 && <span aria-hidden="true" className="w-4 h-px bg-border-base" />}
            <span className={`tip tip-l inline-flex items-center justify-center gap-1.5 h-7 min-w-7 rounded-full border text-xs font-medium
              ${now ? 'px-2.5 bg-accent-soft border-accent text-text-primary'
                : done ? 'bg-success-soft border-success-soft text-success'
                : 'border-border-subtle text-text-disabled'}`}
              tabIndex={0} data-tip={tip} aria-label={`${tip}${done ? ' · done' : now ? ' · in progress' : ''}`}>
              <Icon name={done ? 'check' : s.icon} size={14} />
              {now && s.label}
            </span>
          </li>
        )
      })}
    </ol>
  )
}
