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
  },

  clearWarnings: (projectId: string) => {
    set((s) => ({ warnings: { ...s.warnings, [projectId]: [] } }))
  },

  startGeneration: async (projectId: string, renderOpts?: RenderOpts) => {
    // A new run starts with a clean slate; a stale warning about the previous one
    // would read as a complaint about this one.
    get().clearWarnings(projectId)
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
    if (msg.status === 'done' || msg.status === 'error' || msg.status === 'cancelled') {
      useProjectStore.getState().updateProjectLocally(msg.project_id, {
        status: msg.status,
      })
      if (msg.status === 'done') {
        useProjectStore.getState().fetchProjects()
      }
      get().unsubscribeFromProject(msg.project_id)
    } else {
      useProjectStore.getState().updateProjectLocally(msg.project_id, { status: 'running' })
    }
  },
}))
