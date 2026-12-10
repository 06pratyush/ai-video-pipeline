import { useEffect, useState } from 'react'
import { create } from 'zustand'
import Modal from './Modal'

/**
 * In-app replacements for window.prompt / confirm / alert. They match the rest of the
 * interface, and prompt in particular is not implemented by Electron: it returned null
 * there, so "Save as template" silently did nothing in the installed app.
 */
interface Ask {
  title: string
  body?: string
  input?: { label: string; initial?: string }
  confirm: string
  cancel?: string
  danger?: boolean
  resolve: (value: string | null) => void
}

const useDialogs = create<{ current: Ask | null }>(() => ({ current: null }))

const ask = (a: Omit<Ask, 'resolve'>) =>
  new Promise<string | null>((resolve) => {
    useDialogs.getState().current?.resolve(null)
    useDialogs.setState({ current: { ...a, resolve } })
  })

/** The typed text, or null if cancelled. */
export const promptDialog = (title: string, label: string, initial = '') =>
  ask({ title, input: { label, initial }, confirm: 'Save', cancel: 'Cancel' })

export const confirmDialog = async (
  title: string, body: string, opts: { confirm?: string; cancel?: string; danger?: boolean } = {},
) => (await ask({ title, body, confirm: 'Continue', cancel: 'Cancel', ...opts })) !== null

export const alertDialog = async (title: string, body = '') => {
  await ask({ title, body, confirm: 'OK' })
}

export function DialogHost() {
  const current = useDialogs((s) => s.current)
  const [text, setText] = useState('')
  useEffect(() => setText(current?.input?.initial ?? ''), [current])
  if (!current) return null

  const settle = (value: string | null) => {
    useDialogs.setState({ current: null })
    current.resolve(value)
  }

  return (
    <Modal key={current.title} title={current.title} width="max-w-md" onClose={() => settle(null)}
      footer={<>
        {current.cancel && <button className="btn-ghost" onClick={() => settle(null)}>{current.cancel}</button>}
        <button className={current.danger ? 'btn-danger' : 'btn-primary'} autoFocus={!current.input}
          onClick={() => settle(text)}>{current.confirm}</button>
      </>}>
      {current.body && <p className="text-sm text-text-secondary whitespace-pre-wrap break-words">{current.body}</p>}
      {current.input && (
        <label className="field-label flex flex-col gap-1">{current.input.label}
          <input className="input" autoFocus value={text} onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== 'Enter') return
              // Or the same keypress also presses whatever the next dialog focuses.
              e.preventDefault()
              settle(text)
            }} />
        </label>
      )}
    </Modal>
  )
}
