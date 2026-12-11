import { useState, useEffect } from 'react'
import { api, ModelInfo, CatalogModel, VramStatus } from '@/api/backend'
import { useModelStore } from '@/stores/modelStore'
import Icon from './Icon'
import Modal from './Modal'

const TYPE_LABEL: Record<string, string> = {
  llm: 'LLM', video: 'Video', tts: 'Voice', transcriber: 'Subtitles',
  music: 'Music', upscaler: 'Upscaler', interpolator: 'Interpolation',
}
const TIER_BADGE: Record<string, string> = {
  fast: 'badge-success', balanced: 'badge-warning', premium: 'badge-info',
}

export default function ModelBrowser({ onClose }: { onClose: () => void }) {
  const { models, fetchAll } = useModelStore()
  const [catalog, setCatalog]   = useState<CatalogModel[]>([])
  const [vram, setVram]         = useState<VramStatus | null>(null)
  const [pulling, setPulling]   = useState<string | null>(null)
  const [cacheStats, setCacheStats] = useState<{ total_entries: number; entries_with_hits: number } | null>(null)
  const [tab, setTab]           = useState<'installed' | 'available'>('installed')

  useEffect(() => {
    api.models.catalog().then((c) => setCatalog(c.models)).catch(() => {})
    api.system.vram().then(setVram).catch(() => {})
    api.system.cacheStats().then(setCacheStats).catch(() => {})
  }, [])

  const handleInstallOllama = async (model: CatalogModel) => {
    setPulling(model.id)
    try {
      await api.models.installOllama(model.id)
      // Poll refresh after a delay to pick up the installed model
      setTimeout(() => { fetchAll(); setPulling(null) }, 5000)
    } catch {
      setPulling(null)
    }
  }

  const handleClearCache = async () => {
    await api.system.clearCache()
    const stats = await api.system.cacheStats()
    setCacheStats(stats)
  }

  const installedIds = new Set(models.map((m) => {
    // Map registry id like "ollama:gemma3:4b" back to catalog id
    if (m.source === 'ollama') return 'gemma3-4b'  // rough match
    return m.id.replace('comfyui:', '').replace('kokoro:', '')
  }))

  const grouped = models.reduce<Record<string, ModelInfo[]>>((acc, m) => {
    const t = m.type
    acc[t] = acc[t] ? [...acc[t], m] : [m]
    return acc
  }, {})

  return (
    <Modal title="Models" width="max-w-3xl" onClose={onClose}
      subtitle={vram && (
        <span className="flex items-center gap-2">
          <span className="bar w-24 block"><span className="block" style={{ width: `${vram.pct_used}%` }} /></span>
          <span className="font-mono">
            {Math.round(vram.used_mb / 1024 * 10) / 10} / {Math.round(vram.total_mb / 1024 * 10) / 10} GB VRAM
          </span>
        </span>
      )}>
      <div className="flex items-center gap-1 border-b border-border-subtle -mt-3 mb-4">
        {(['installed', 'available'] as const).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={`h-10 px-4 -mb-px text-sm border-b-2 transition-colors
              ${tab === t
                ? 'border-accent text-text-primary font-medium'
                : 'border-transparent text-text-secondary hover:text-text-primary'}`}>
            {t === 'installed' ? `Installed (${models.length})` : 'Available'}
          </button>
        ))}
        <span className="flex-1" />
        <button className="btn-ghost btn-sm" onClick={() => fetchAll()}><Icon name="reset" size={14} />Refresh</button>
      </div>

      {tab === 'installed' && (
        <div className="flex flex-col gap-4">
          {Object.keys(grouped).length === 0 && (
            <p className="text-text-secondary text-center py-8">
              No models detected. Make sure Ollama is running and ComfyUI is configured.
            </p>
          )}
          {Object.entries(grouped).map(([type, items]) => (
            <section key={type}>
              <h3 className="group-label mb-2">{TYPE_LABEL[type] ?? type}</h3>
              <div className="flex flex-col gap-1.5">
                {items.map((m) => (
                  <div key={m.id} className="flex items-center gap-3 px-3 py-2 rounded-lg bg-bg-surface border border-border-subtle">
                    <Icon name="check" className="text-success" />
                    <div className="flex-1 min-w-0">
                      <div className="font-medium truncate">{m.name}</div>
                      <div className="text-xs text-text-secondary truncate">{m.description}</div>
                    </div>
                    {m.size_mb > 0 && (
                      <span className="font-mono text-xs text-text-secondary shrink-0">
                        {m.size_mb > 1024 ? `${(m.size_mb / 1024).toFixed(1)} GB` : `${m.size_mb} MB`}
                      </span>
                    )}
                  </div>
                ))}
              </div>
            </section>
          ))}

          {cacheStats && (
            <div className="card flex items-center gap-3">
              <div className="flex-1">
                <h3 className="card-title">Generation cache</h3>
                <p className="text-xs text-text-secondary">
                  {cacheStats.total_entries} entries · {cacheStats.entries_with_hits} with cache hits
                </p>
              </div>
              <button className="btn-danger btn-sm" onClick={handleClearCache}>Clear</button>
            </div>
          )}
        </div>
      )}

      {tab === 'available' && (
        <div className="flex flex-col gap-2">
          {catalog.map((m) => (
            <div key={m.id} className="flex items-start gap-3 p-3 rounded-lg bg-bg-surface border border-border-subtle">
              <div className="flex-1 min-w-0">
                <div className="flex flex-wrap items-center gap-2 mb-1">
                  <span className="font-medium">{m.name}</span>
                  <span className={TIER_BADGE[m.quality_tier] ?? 'badge-muted'}>{m.quality_tier}</span>
                  <span className="badge-muted">{TYPE_LABEL[m.type] ?? m.type}</span>
                  {m.non_commercial && (
                    <span className="badge-warning"
                      title="Licensed for non-commercial use only. Do not use it for monetised videos.">
                      <Icon name="alert" size={12} />non-commercial
                    </span>
                  )}
                </div>
                <p className="text-xs text-text-secondary mb-1.5">{m.description}</p>
                <div className="flex flex-wrap gap-3 font-mono text-xs text-text-disabled">
                  <span>{m.size_gb} GB</span>
                  <span>{Math.round(m.vram_required_mb / 1024)} GB VRAM</span>
                  <span>{m.install_method}</span>
                  {m.license && <span>{m.license}</span>}
                </div>
              </div>
              {m.install_method === 'ollama' ? (
                <button className="btn-primary btn-sm shrink-0" disabled={pulling === m.id}
                  onClick={() => handleInstallOllama(m)}>
                  <Icon name="download" size={14} />{pulling === m.id ? 'Pulling…' : 'Install'}
                </button>
              ) : m.install_method === 'huggingface' || m.install_method === 'direct' ? (
                <span className="badge-muted font-mono shrink-0" title={`python scripts/setup_models.py ${m.id}`}>
                  setup_models.py
                </span>
              ) : (
                <span className="badge-muted font-mono shrink-0">pip install</span>
              )}
            </div>
          ))}
        </div>
      )}
    </Modal>
  )
}
