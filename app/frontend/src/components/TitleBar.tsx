import { SystemStatus, VramStatus } from '@/api/backend'
import { useThemeStore } from '@/stores/themeStore'
import Icon from './Icon'
import Logo from './Logo'

const gb = (mb: number) => Math.round(mb / 102.4) / 10

export default function TitleBar({ systemStatus, vram, onSearch }: {
  systemStatus: SystemStatus | null; vram: VramStatus | null; onSearch: () => void
}) {
  const { theme, toggle } = useThemeStore()
  const hw = systemStatus?.hardware
  const ollama = systemStatus?.services.ollama.running
  const platform = window.electronAPI?.platform
  const full = !!vram && vram.pct_used > 85
  const other = theme === 'dark' ? 'Light theme' : 'Dark theme'
  const gpuTip = hw ? `${hw.gpu_name} · Ollama ${ollama ? 'ready' : 'not running'}` : 'Checking hardware'

  return (
    <header
      className="frost drag-region h-12 flex items-center gap-4 shrink-0 z-20"
      style={{
        background: 'var(--titlebar)',
        borderBottom: '1px solid var(--hairline)',
        // Clear the traffic lights on macOS and the caption buttons on Windows.
        paddingLeft: platform === 'darwin' ? 84 : 16,
        paddingRight: platform === 'win32' ? 'calc(100vw - env(titlebar-area-width, 100vw) + 12px)' : 16,
      }}
    >
      <div className="flex items-center gap-2.5 w-[224px] shrink-0">
        <Logo />
        <span className="font-semibold">AI Video Studio</span>
      </div>

      <button onClick={onSearch}
        className="no-drag flex-1 max-w-[480px] min-w-0 h-8 flex items-center gap-2 px-3 rounded-lg border border-border-subtle bg-bg-base text-text-disabled text-[13px] hover:border-border-base transition-colors">
        <Icon name="search" />
        <span className="flex-1 text-left truncate">Search projects and actions…</span>
        <kbd className="font-mono text-[11px] px-1.5 border border-border-subtle rounded">
          {platform === 'darwin' ? '⌘ K' : 'Ctrl K'}
        </kbd>
      </button>

      <div className="no-drag ml-auto flex items-center gap-3 text-xs text-text-secondary">
        {vram && vram.total_mb > 0 && (
          <div className="tip flex items-center gap-2" tabIndex={0} role="img"
            data-tip={`Video memory (VRAM) · ${gb(vram.used_mb)} of ${gb(vram.total_mb)} GB used`}
            aria-label={`Video memory, ${gb(vram.used_mb)} of ${gb(vram.total_mb)} gigabytes used`}>
            <Icon name={full ? 'alert' : 'vram'} className={full ? 'text-warning' : ''} />
            <div className="w-[72px] h-1.5 rounded-full bg-bg-muted overflow-hidden">
              <div className={`h-full rounded-full transition-all ${full ? 'bg-warning' : 'bg-accent'}`}
                style={{ width: `${vram.pct_used}%` }} />
            </div>
            <span className="font-mono tabular-nums text-text-primary whitespace-nowrap">
              {gb(vram.used_mb)} / {gb(vram.total_mb)} GB
            </span>
          </div>
        )}
        <span className="tip tip-r relative grid place-items-center w-8 h-8" tabIndex={0} role="img"
          data-tip={gpuTip} aria-label={gpuTip}>
          <Icon name="vram" size={18} />
          <span className={`absolute right-1 bottom-1 w-2 h-2 rounded-full ring-2 ring-bg-surface ${ollama ? 'bg-success' : 'bg-warning'}`} />
        </span>
        <button className="icon-btn tip tip-r" data-tip={other} aria-label={`Switch to ${other.toLowerCase()}`} onClick={toggle}>
          <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={18} />
        </button>
      </div>
    </header>
  )
}
