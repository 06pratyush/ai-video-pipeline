import { RenderOpts, Skill } from '@/api/backend'
import Icon from './Icon'

const KEYS = ['subtitles', 'music', 'interpolation', 'upscaling'] as const
export type QualityKey = (typeof KEYS)[number]

/** What a skill turns on by itself. */
export const skillQuality = (skill?: Skill) =>
  ({ subtitles: !!skill?.subtitles, music: !!skill?.music_mood })

/** The on/off render options, as a row of toggle chips. */
export default function QualityChips({ label, opts, onToggle }: {
  label: string; opts: RenderOpts; onToggle: (key: QualityKey) => void
}) {
  return (
    <fieldset>
      <legend className="field-label mb-1.5">{label}</legend>
      <div className="flex flex-wrap gap-2">
        {KEYS.map((k) => (
          <button key={k} type="button" aria-pressed={opts[k]} onClick={() => onToggle(k)}
            className={`inline-flex items-center gap-1.5 h-8 px-3 rounded-full border text-[13px] capitalize transition-colors
              ${opts[k]
                ? 'border-accent bg-accent-soft text-text-primary'
                : 'border-border-subtle bg-bg-surface text-text-secondary hover:border-border-base'}`}>
            {opts[k] && <Icon name="check" size={14} />}{k}
          </button>
        ))}
      </div>
    </fieldset>
  )
}
