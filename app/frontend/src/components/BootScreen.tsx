import { useEffect, useState } from 'react'
import { useModelStore } from '@/stores/modelStore'
import { useThemeStore } from '@/stores/themeStore'
import Icon from './Icon'
import Logo, { MiniLoader } from './Logo'

type Status = 'waiting' | 'running' | 'done' | 'error'

const LABELS = ['Connecting to the local engine', 'Loading models', 'Loading skills', 'Reading system status']

export default function BootScreen({ onReady }: { onReady: () => void }) {
  const { checkDaemon, fetchAll } = useModelStore()
  const [steps, setSteps] = useState<Status[]>(['running', 'waiting', 'waiting', 'waiting'])
  const [error, setError] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let attempts = 0
    let stopped = false
    let timer: ReturnType<typeof setTimeout>
    const maxAttempts = 15

    const tryConnect = async () => {
      attempts++
      const ok = await checkDaemon()
      if (stopped) return
      if (!ok) {
        if (attempts >= maxAttempts) {
          setSteps(['error', 'waiting', 'waiting', 'waiting'])
          setError(true)
          return
        }
        timer = setTimeout(tryConnect, 2000)
        return
      }
      setSteps(['done', 'running', 'running', 'running'])
      try {
        // race fetchAll against a 10s timeout so a slow backend doesn't block forever
        await Promise.race([
          fetchAll(),
          new Promise((_, reject) => setTimeout(() => reject(new Error('timeout')), 10_000)),
        ])
      } catch {
        // non-fatal — proceed anyway with whatever loaded
      }
      if (stopped) return
      setSteps(['done', 'done', 'done', 'done'])
      timer = setTimeout(onReady, 300)
    }

    tryConnect()
    return () => { stopped = true; clearTimeout(timer) }
  }, [attempt]) // eslint-disable-line react-hooks/exhaustive-deps

  // This screen is dark in both themes, so the window buttons over it must be light.
  useEffect(() => {
    window.electronAPI?.setTheme('dark')
    return () => window.electronAPI?.setTheme(useThemeStore.getState().theme)
  }, [])

  const retry = () => {
    setError(false)
    setSteps(['running', 'waiting', 'waiting', 'waiting'])
    setAttempt((n) => n + 1)
  }

  // Always Polar Night, in either theme: this is the one screen that is all brand.
  return (
    <div data-theme="dark" className="drag-region h-full relative overflow-hidden flex items-center justify-center text-[#F2F7FC]"
      style={{ background: 'radial-gradient(90% 70% at 50% 38%, #1F4A75 0%, #13233A 45%, #101722 80%)' }}>
      <div aria-hidden="true" className="absolute -right-[180px] -top-[200px] w-[720px] h-[720px] rounded-full"
        style={{ border: '36px solid rgba(185,221,247,.06)', transform: 'rotate(-24deg) scaleX(1.6)' }} />
      <div aria-hidden="true" className="absolute -left-[240px] -bottom-[320px] w-[760px] h-[760px] rounded-full"
        style={{ border: '24px solid rgba(185,221,247,.05)', transform: 'rotate(30deg) scaleX(1.7)' }} />

      <div role="status" aria-live="polite" className="no-drag relative w-[380px] max-w-full flex flex-col items-center gap-7 p-6">
        <span className="relative grid place-items-center w-40 h-40">
          <span className="boot-glow absolute inset-0 rounded-full" style={{ background: 'radial-gradient(circle, rgba(120,189,242,.42), transparent 68%)' }} />
          <span className="relative"><Logo size={112} animated={!error} /></span>
        </span>
        <div className="text-center">
          <h1 className="text-[28px] leading-tight font-semibold tracking-[-0.01em]">AI Video Studio</h1>
          <p className="mt-1.5 text-[#A8B9C9]">Getting your local models ready. Nothing leaves this computer.</p>
        </div>
        {!error && (
          <div className="w-full h-1 rounded-full bg-white/10 overflow-hidden">
            <div className="boot-bar w-2/5 h-full rounded-full" style={{ background: 'linear-gradient(90deg, transparent, #78BDF2, transparent)' }} />
          </div>
        )}
        <ol className="w-full px-5 py-4 rounded-glass" style={{
          background: 'rgba(25,35,48,.85)', border: '1px solid rgba(242,247,252,.12)', boxShadow: 'inset 0 1px 0 rgba(242,247,252,.08)',
        }}>
          {LABELS.map((label, i) => (
            <li key={label} className="flex items-center gap-3 h-8">
              <span className="w-4 grid place-items-center">
                {steps[i] === 'done' ? <Icon name="check" className="text-success" />
                  : steps[i] === 'error' ? <Icon name="alert" className="text-error" />
                  : steps[i] === 'running' ? <MiniLoader />
                  : <span className="w-2 h-2 rounded-full border-[1.5px] border-[#8CA0B3]" />}
              </span>
              <span className={steps[i] === 'running' ? 'font-medium' : steps[i] === 'error' ? 'text-error' : 'text-[#A8B9C9]'}>{label}</span>
            </li>
          ))}
        </ol>
        {error && (
          <div className="text-center text-sm flex flex-col items-center gap-3">
            <p className="text-error">The local engine did not answer on port 7860.<br />If you run from source, start it with start.bat.</p>
            <button className="btn-featured" onClick={retry}>Try again</button>
          </div>
        )}
      </div>
    </div>
  )
}
