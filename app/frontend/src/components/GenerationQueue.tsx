import { useEffect } from 'react'
import { useQueueStore } from '@/stores/queueStore'
import { useProjectStore } from '@/stores/projectStore'
import { ProgressMessage } from '@/api/backend'
import Icon from './Icon'
import { stageLabel } from './ProjectHeader'

export default function GenerationQueue() {
  const { items, progress, fetchQueue, cancelItem } = useQueueStore()
  const { projects } = useProjectStore()

  useEffect(() => {
    const tick = () => { fetchQueue().catch(() => {}) }
    tick()
    const interval = setInterval(tick, 5000)
    return () => clearInterval(interval)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  // Combine queue items with live progress
  const activeItems = items.filter((i) => i.status === 'queued' || i.status === 'running')

  if (activeItems.length === 0) return null

  return (
    <div role="status" aria-label="Generation queue" className="frost shrink-0 max-h-32 overflow-y-auto px-8 py-2"
      style={{ background: 'var(--titlebar)', borderTop: '1px solid var(--hairline)' }}>
      {activeItems.map((item) => {
        const proj = projects.find((p) => p.id === item.project_id)
        const live: ProgressMessage | undefined = progress[item.project_id]
        const running = item.status === 'running'
        const pct = Math.round((live ? live.progress : item.progress) * 100)

        return (
          <div key={item.id} className="flex items-center gap-4 h-9 text-[13px]">
            <span className={running ? 'badge-info' : 'badge-muted'}>
              <Icon name={running ? 'ai' : 'queue'} size={12} />{running ? 'Generating' : 'Queued'}
            </span>
            <span className="font-medium truncate max-w-[220px]">{proj?.name ?? item.project_id.slice(0, 8)}</span>
            <span className="text-text-secondary truncate">{running ? stageLabel(live?.stage ?? item.stage) : 'Starts after current'}</span>
            <div className="bar flex-1 min-w-[80px]">{running && <div style={{ width: `${pct}%` }} />}</div>
            {running && <span className="font-mono tabular-nums">{pct}%</span>}
            <button className="icon-btn icon-btn-danger" aria-label={`Cancel ${proj?.name ?? 'job'}`} onClick={() => cancelItem(item.id)}>
              <Icon name="close" />
            </button>
          </div>
        )
      })}
    </div>
  )
}
