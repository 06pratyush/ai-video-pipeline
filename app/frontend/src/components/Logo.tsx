import { useId } from 'react'

const FACETS = ['M18 13 37 24 24.33 24z', 'M37 24 18 35 24.33 24z', 'M18 35 18 13 24.33 24z']

/** The tile mark: a play button cut into three ice facets. `animated` makes it the loader. */
export default function Logo({ size = 26, animated = false }: { size?: number; animated?: boolean }) {
  const id = useId()
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" role="img" aria-label="AI Video Studio"
      className={`shrink-0 ${animated ? 'mk-anim' : ''}`}>
      <defs>
        <linearGradient id={`${id}g`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#172B42" />
          <stop offset="0.6" stopColor="#1F4A75" />
          <stop offset="1" stopColor="#2670AD" />
        </linearGradient>
        <clipPath id={`${id}c`}><path d="M18 13 37 24 18 35z" /></clipPath>
      </defs>
      <rect x="2" y="2" width="44" height="44" rx="12" fill={`url(#${id}g)`} />
      <rect x="2.5" y="2.5" width="43" height="43" rx="11.5" fill="none" stroke="rgba(255,255,255,0.18)" />
      {['#B9DDF7', '#78BDF2', '#E5F2FC'].map((fill, i) => (
        <path key={fill} d={FACETS[i]} fill={fill} className={`mk-f mk-f${i + 1}`} />
      ))}
      {animated && (
        <g clipPath={`url(#${id}c)`}>
          <rect x="0" y="6" width="8" height="40" fill="rgba(255,255,255,0.75)" className="mk-shine" />
        </g>
      )}
    </svg>
  )
}

/** The inline loader, for beside a word. */
export function MiniLoader({ size = 16 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="13 9 28 30" aria-hidden="true" className="mk-mini shrink-0">
      <path d={FACETS[0]} fill="#78BDF2" />
      <path d={FACETS[1]} fill="#2670AD" />
      <path d={FACETS[2]} fill="#B9DDF7" />
    </svg>
  )
}
