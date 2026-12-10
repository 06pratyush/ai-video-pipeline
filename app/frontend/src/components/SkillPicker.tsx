import { useModelStore } from '@/stores/modelStore'
import { Skill } from '@/api/backend'

const PACING_LABEL: Record<string, string> = { slow: 'Slow', medium: 'Medium', fast: 'Fast' }

const VOICE_SHORT: Record<string, string> = {
  af_sarah: 'Sarah', af_bella: 'Bella', af_heart: 'Heart', af_nicole: 'Nicole',
  am_adam: 'Adam', am_michael: 'Michael', bf_emma: 'Emma', bm_george: 'George',
}

export default function SkillPicker({
  value, onChange,
}: { value: string | null; onChange: (id: string | null) => void }) {
  const { skills } = useModelStore()

  return (
    <div className="flex flex-col gap-1.5 max-h-[320px] overflow-y-auto -mr-2 pr-2">
      {skills.map((skill) => (
        <SkillCard
          key={skill.id}
          skill={skill}
          selected={value === skill.id}
          onSelect={() => onChange(value === skill.id ? null : skill.id)}
        />
      ))}
    </div>
  )
}

function SkillCard({ skill, selected, onSelect }: {
  skill: Skill; selected: boolean; onSelect: () => void
}) {
  const facts = [
    PACING_LABEL[skill.scene_pacing] ?? skill.scene_pacing,
    skill.aspect_ratio,
    VOICE_SHORT[skill.voice] ?? skill.voice,
    skill.subtitles && 'CC',
  ].filter(Boolean)

  return (
    <button onClick={onSelect} aria-pressed={selected} title={skill.description}
      className={`text-left px-3 py-2 rounded-lg border shrink-0 transition-colors
        ${selected ? 'border-accent bg-accent-soft' : 'border-border-subtle hover:border-border-base hover:bg-bg-base'}`}>
      <span className="block font-medium">{skill.name}</span>
      <span className="block text-xs text-text-secondary truncate">{facts.join(' · ')}</span>
    </button>
  )
}
