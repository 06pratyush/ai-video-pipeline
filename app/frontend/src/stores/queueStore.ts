import { create } from 'zustand'
import { api, QueueItem, ProgressMessage, RenderOpts, connectProgressWS } from '@/api/backend'
import { useProjectStore } from './projectStore'

interface QueueStore {
  items: QueueItem[]
  progress: Record<string, ProgressMessage>
  // Warnings are kept apart from `progress`, which holds only the latest message per
  // project: a warning written there would blank the bar to 0% and leave it reading
  // "warning" until the next real event, which during a keyframe render is a minute
  // away. They accumulate instead, because a render can raise more than one.
  warnings: Record<string, string[]>
  sockets: Record<string, WebSocket>

  fetchQueue: () => Promise<void>
  startGeneration: (projectId: string, renderOpts?: RenderOpts) => Promise<void>
  cancelItem: (queueItemId: string) => Promise<void>
  subscribeToProject: (projectId: string) => void
  unsubscribeFromProject: (projectId: string) => void
  handleProgress: (msg: ProgressMessage) => void
  clearWarnings: (projectId: string) => void
}

export const useQueueStore = create<QueueStore>((set, get) => ({
  items: [],
  progress: {},
  warnings: {},
  sockets: {},

  fetchQueue: async () => {
    const items = await api.generation.queue()
    set({ items })

    // Jobs this window did not start by hand (batch, long-form, one resumed at launch)
    // report progress too. Only the running one: a waiting job has nothing to say yet.
    for (const i of items) if (i.status === 'running') get().subscribeToProject(i.project_id)

    // A job that ended while nobody was listening left its project looking busy.
    const { projects, fetchProjects } = useProjectStore.getState()
    const busy = new Set(items.map((i) => i.project_id))
    if (projects.some((p) => (p.status === 'running' || p.status === 'queued') && !busy.has(p.id))) {
      await fetchProjects()
    }
  },

  clearWarnings: (projectId: string) => {
    set((s) => ({ warnings: { ...s.warnings, [projectId]: [] } }))
  },

  startGeneration: async (projectId: string, renderOpts?: RenderOpts) => {
    // A new run starts with a clean slate; a stale warning about the previous one
    // would read as a complaint about this one.
    get().clearWarnings(projectId)
    set((s) => {
      const progress = { ...s.progress }
      delete progress[projectId]
      return { progress }
    })
    await api.generation.start(projectId, renderOpts)
    useProjectStore.getState().updateProjectLocally(projectId, { status: 'queued' })
    get().subscribeToProject(projectId)
    get().fetchQueue()
  },

  cancelItem: async (queueItemId: string) => {
    await api.generation.cancel(queueItemId)
    get().fetchQueue()
  },

  subscribeToProject: (projectId: string) => {
    if (get().sockets[projectId]) return
    const ws = connectProgressWS(
      projectId,
      (msg) => get().handleProgress(msg),
      () => {
        set((s) => {
          const sockets = { ...s.sockets }
          delete sockets[projectId]
          return { sockets }
        })
      }
    )
    set((s) => ({ sockets: { ...s.sockets, [projectId]: ws } }))
  },

  unsubscribeFromProject: (projectId: string) => {
    const ws = get().sockets[projectId]
    if (ws) {
      ws.close()
      set((s) => {
        const sockets = { ...s.sockets }
        delete sockets[projectId]
        return { sockets }
      })
    }
  },

  handleProgress: (msg: ProgressMessage) => {
    if (msg.ping) return
    if (msg.stage === 'warning') {
      const text = (msg.message || '').trim()
      set((s) => {
        const had = s.warnings[msg.project_id] || []
        return had.includes(text)
          ? s
          : { warnings: { ...s.warnings, [msg.project_id]: [...had, text] } }
      })
      return
    }
    set((s) => ({ progress: { ...s.progress, [msg.project_id]: msg } }))

    // 'cancelled' is terminal too. Omitting it left the UI pinned to "running"
    // forever after a cancel, with the socket still open.
    const store = useProjectStore.getState()
    if (msg.status === 'done' || msg.status === 'error' || msg.status === 'cancelled') {
      store.updateProjectLocally(msg.project_id, { status: msg.status })
      if (msg.status === 'done') store.fetchProjects()
      // The scene list was read before the render wrote any scenes.
      store.fetchScenes(msg.project_id).catch(() => {})
      get().unsubscribeFromProject(msg.project_id)
    } else if (store.projects.find((p) => p.id === msg.project_id)?.status !== 'running') {
      store.updateProjectLocally(msg.project_id, { status: 'running' })
    }
  },
}))
