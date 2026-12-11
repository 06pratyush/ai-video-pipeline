/**
 * The icon dictionary: rounded 2 px stroke over a 22% tint of the same shape.
 * One icon means one thing across the whole app.
 */
const PATHS = {
  vram: 'M7 7h10v10H7zM9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3',
  scenes: 'M3 5h18v14H3zM7 5v14M17 5v14M3 9h4M3 15h4M17 9h4M17 15h4',
  landscape: 'M3 6h18v12H3z',
  portrait: 'M7 3h10v18H7z',
  resolution: 'M4 9V4h5M20 15v5h-5M15 4h5v5M9 20H4v-5',
  time: 'M12 7v5l3 2M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z',
  skill: 'M15 4V2M15 10V8M11 6h2M17 6h2M3 21l12-12',
  script: 'M4 6h16M4 12h16M4 18h10',
  ai: 'M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z',
  frames: 'M3 5h18v14H3zM3 16l5-5 4 4 3-3 6 6M15 9h.01',
  voice: 'M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5 11a7 7 0 0 0 14 0M12 18v3',
  music: 'M9 18V5l12-2v13M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM21 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0z',
  assemble: 'M12 2 2 7l10 5 10-5zM2 17l10 5 10-5M2 12l10 5 10-5',
  history: 'M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2',
  queue: 'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01',
  folder: 'M3 6a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
  reset: 'M3 7v6h6M3 13a9 9 0 1 0 3-7',
  file: 'M6 2h8l6 6v14H6zM14 2v6h6',
  models: 'M12 2 3 7v10l9 5 9-5V7zM3 7l9 5 9-5M12 12v10',
  templates: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  batch: 'M3 7h18M3 12h18M3 17h18',
  longform: 'M4 5h16v14H4zM8 5v14M16 5v14',
  search: 'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-3.5-3.5',
  plus: 'M12 5v14M5 12h14',
  close: 'M18 6 6 18M6 6l12 12',
  check: 'm5 12 5 5L20 7',
  play: 'M7 4v16l13-8z',
  download: 'M12 4v11M7 11l5 5 5-5M4 20h16',
  trash: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13',
  lock: 'M6 11h12v9H6zM8 11V8a4 4 0 0 1 8 0v3',
  unlock: 'M6 11h12v9H6zM8 11V8a4 4 0 0 1 7.5-2',
  alert: 'M12 4 2.5 20h19zM12 10v4M12 17h.01',
  sun: 'M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4',
  moon: 'M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z',
  chevron: 'm9 6 6 6-6 6',
  cast: 'M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0z',
} as const

export type IconName = keyof typeof PATHS

/** Glyphs that are only strokes; a tinted fill would draw a stray wedge inside them. */
const STROKE_ONLY = new Set<IconName>(['script', 'queue', 'batch', 'plus', 'close', 'check', 'chevron', 'reset', 'skill'])

export default function Icon({ name, size = 16, className = '' }: {
  name: IconName; size?: number; className?: string
}) {
  const d = PATHS[name]
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"
      className={`shrink-0 ${className}`}>
      {!STROKE_ONLY.has(name) && <path d={d} fill="currentColor" fillOpacity={0.22} stroke="none" />}
      <path d={d} fill={name === 'play' ? 'currentColor' : 'none'} />
    </svg>
  )
}
