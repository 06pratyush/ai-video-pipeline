import { useState } from 'react'
import { useProjectStore } from '@/stores/projectStore'
import { useThemeStore } from '@/stores/themeStore'
import type { Tool } from '@/App'
import Icon, { IconName } from './Icon'
import { Tab, TABS } from './ProjectHeader'

interface Entry { group: string; icon: IconName; label: string; hint?: string; run: () => void }

const TAB_ICON: Record<Tab, IconName> = { script: 'script', scenes: 'scenes', cast: 'cast', render: 'play' }

export default function CommandPalette({ onClose, onTool, onTab }: {
  onClose: () => void; onTool: (t: Tool) => void; onTab: (t: Tab) => void
}) {
  const { projects, activeProjectId, setActiveProject } = useProjectStore()
  const { theme, toggle } = useThemeStore()
  const [query, setQuery] = useState('')
  const [at, setAt] = useState(0)

  const action = (icon: IconName, label: string, run: () => void): Entry => ({ group: 'Actions', icon, label, run })
  const all: Entry[] = [
    action('plus', 'New project', () => onTool('new')),
    ...(activeProjectId ? [
      ...TABS.map((t) => action(TAB_ICON[t], `Go to ${t}`, () => onTab(t))),
      action('history', 'Version history', () => onTool('versions')),
    ] : []),
    action('models', 'Models', () => onTool('models')),
    action('templates', 'Templates', () => onTool('templates')),
    action('batch', 'Batch', () => onTool('batch')),
    action('longform', 'Long-form', () => onTool('longform')),
    action(theme === 'dark' ? 'sun' : 'moon', `Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`, toggle),
    ...projects.map((p): Entry => ({
      group: 'Projects', icon: 'scenes', label: p.name, hint: p.status, run: () => setActiveProject(p.id),
    })),
  ]
  const q = query.trim().toLowerCase()
  const shown = q ? all.filter((e) => e.label.toLowerCase().includes(q)) : all
  const cur = Math.min(at, Math.max(shown.length - 1, 0))

  const run = (e?: Entry) => { if (e) { onClose(); e.run() } }

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      const next = Math.max(0, Math.min(cur + (e.key === 'ArrowDown' ? 1 : -1), shown.length - 1))
      setAt(next)
      document.getElementById(`cmd-${next}`)?.scrollIntoView({ block: 'nearest' })
    } else if (e.key === 'Enter') {
      e.preventDefault()
      run(shown[cur])
    } else if (e.key === 'Escape') onClose()
  }

  return (
    <div className="scrim !items-start !pt-[12vh]" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div role="dialog" aria-modal="true" aria-label="Command palette" className="glass w-full max-w-xl overflow-hidden animate-scale-in">
        <div className="flex items-center gap-3 px-4 h-12 border-b border-border-subtle">
          <Icon name="search" className="text-text-secondary" />
          <input autoFocus value={query} onKeyDown={onKeyDown}
            onChange={(e) => { setQuery(e.target.value); setAt(0) }}
            role="combobox" aria-expanded="true" aria-controls="cmd-list" aria-activedescendant={`cmd-${cur}`}
            aria-label="Search projects and actions" placeholder="Search projects and actions…"
            className="flex-1 min-w-0 bg-transparent !outline-none placeholder:text-text-disabled" />
          <kbd className="font-mono text-[11px] px-1.5 border border-border-subtle rounded text-text-disabled">Esc</kbd>
        </div>
        <ul id="cmd-list" role="listbox" className="max-h-[50vh] overflow-y-auto p-2">
          {shown.length === 0 && <li className="p-4 text-center text-text-secondary">Nothing matches “{query}”.</li>}
          {shown.map((e, i) => (
            <li key={i} role="presentation">
              {(i === 0 || shown[i - 1].group !== e.group) && <div className="group-label px-3 pt-2 pb-1">{e.group}</div>}
              <div id={`cmd-${i}`} role="option" aria-selected={i === cur} onClick={() => run(e)} onMouseMove={() => setAt(i)}
                className={`flex items-center gap-3 h-10 px-3 rounded-lg cursor-pointer ${i === cur ? 'bg-accent-soft' : ''}`}>
                <Icon name={e.icon} className="text-text-secondary" />
                <span className="flex-1 truncate">{e.label}</span>
                {e.hint && <span className="text-xs text-text-secondary">{e.hint}</span>}
              </div>
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}
