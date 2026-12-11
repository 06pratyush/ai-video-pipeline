import { useEffect, useRef, useState } from 'react'
import Icon, { IconName } from './Icon'
import Logo, { MiniLoader } from './Logo'

export interface SetupMessage {
  step: string
  status?: 'running' | 'done' | 'error' | 'skip'
  message?: string
  detail?: string
  pct?: number
}

interface StepState {
  id: string
  label: string
  status: 'waiting' | 'running' | 'done' | 'error' | 'skip'
  message: string
  detail: string
}

const STEP_LABELS: Record<string, string> = {
  python_check: 'Python version check',
  gpu_detect:   'GPU detection',
  venv:         'Python environment',
  pytorch:      'PyTorch installation',
  deps:         'Backend dependencies',
  ffmpeg:       'FFmpeg',
  ollama:       'Ollama LLM server',
  llm:          'Language model download',
  comfyui:      'ComfyUI video engine',
  wan_model:    'Wan2.1 video model',
  frontend:     'Frontend dependencies',
}

const STEP_ORDER = Object.keys(STEP_LABELS)

export default function SetupScreen({ onComplete }: { onComplete: () => void }) {
  const [steps, setSteps] = useState<StepState[]>(
    STEP_ORDER.map((id) => ({
      id,
      label: STEP_LABELS[id],
      status: 'waiting',
      message: '',
      detail: '',
    }))
  )
  const [progress, setProgress]     = useState(0)
  const [logs, setLogs]             = useState<string[]>([])
  const [showLogs, setShowLogs]     = useState(false)
  const [fatal, setFatal]           = useState<string | null>(null)
  const [complete, setComplete]     = useState(false)
  const [retrying, setRetrying]     = useState(false)
  const logsEndRef                  = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (logsEndRef.current) logsEndRef.current.scrollIntoView({ behavior: 'smooth' })
  }, [logs])

  // Subscribe to IPC events from Electron main process
  useEffect(() => {
    const api = window.electronAPI
    if (!api?.onSetupMessage) {
      // In browser dev mode — simulate a fast "already set up" flow
      simulateDev(setSteps, setProgress, setComplete, onComplete)
      return
    }

    const unsub = api.onSetupMessage((msg: SetupMessage) => {
      if (msg.step === 'log') {
        setLogs((l) => [...l.slice(-499), msg.message ?? ''])
        return
      }
      if (msg.step === 'progress') {
        setProgress(msg.pct ?? 0)
        return
      }
      if (msg.step === 'fatal') {
        setFatal(msg.message ?? 'Setup failed')
        return
      }
      if (msg.step === 'complete') {
        setProgress(100)
        setComplete(true)
        setTimeout(onComplete, 1500)
        return
      }
      if (msg.step === 'start' || msg.step === 'gpu_detect') {
        if (msg.step === 'gpu_detect') {
          setLogs((l) => [...l, msg.message ?? ''])
        }
        return
      }

      // Normal step update
      setSteps((prev) =>
        prev.map((s) =>
          s.id === msg.step
            ? { ...s, status: msg.status ?? 'running', message: msg.message ?? '', detail: msg.detail ?? '' }
            : s
        )
      )
    })

    api.startSetup()
    return () => unsub?.()
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const handleRetry = () => {
    setRetrying(true)
    setFatal(null)
    setSteps((prev) => prev.map((s) => ({ ...s, status: s.status === 'error' ? 'waiting' : s.status })))
    const api = window.electronAPI
    api?.startSetup()
    setRetrying(false)
  }

  const activeStep = steps.find((s) => s.status === 'running')
  const doneCount  = steps.filter((s) => s.status === 'done' || s.status === 'skip').length

  return (
    <div className="flex flex-col h-full animate-fade-in" style={{ background: 'var(--ambient)' }}>
      <header className="drag-region frost flex items-center gap-2.5 h-12 px-4 shrink-0"
        style={{
          background: 'var(--titlebar)', borderBottom: '1px solid var(--hairline)',
          paddingLeft: window.electronAPI?.platform === 'darwin' ? 84 : 16,
          paddingRight: window.electronAPI?.platform === 'win32' ? 'calc(100vw - env(titlebar-area-width, 100vw) + 12px)' : 16,
        }}>
        <Logo />
        <span className="font-semibold">AI Video Studio</span>
        <span className="text-text-secondary">First-run setup</span>
        <span className="ml-auto font-mono text-xs text-text-secondary">
          {complete ? 'Complete' : `${doneCount} / ${steps.length} steps`}
        </span>
      </header>

      <div className="flex-1 flex min-h-0">
        <ol className="w-72 shrink-0 border-r border-border-subtle bg-bg-surface overflow-y-auto p-3 flex flex-col gap-1">
          {steps.map((step) => <StepRow key={step.id} step={step} />)}
        </ol>

        <div className="flex-1 flex flex-col gap-4 p-6 min-w-0 overflow-y-auto">
          <div>
            <div className="flex justify-between gap-4 mb-2">
              <h1 className="text-xl font-semibold">
                {complete ? 'All set' : fatal ? 'Setup stopped' : activeStep ? activeStep.label : 'Getting ready'}
              </h1>
              <span className="font-mono tabular-nums">{progress}%</span>
            </div>
            <div className="bar !h-2"><div style={{ width: `${progress}%` }} /></div>
          </div>

          {activeStep && !fatal && (
            <div className="card flex gap-3">
              <MiniLoader size={20} />
              <div className="min-w-0">
                <p>{activeStep.message || 'Working…'}</p>
                {activeStep.detail && <p className="font-mono text-xs text-text-secondary mt-1 break-words">{activeStep.detail}</p>}
              </div>
            </div>
          )}

          {fatal && (
            <div role="alert" className="rounded-card p-4 bg-error-soft border border-error/30">
              <p className="flex items-center gap-2 font-medium text-error"><Icon name="alert" />Setup failed</p>
              <p className="text-[13px] text-text-secondary mt-1 mb-4 break-words">{fatal}</p>
              <button className="btn-primary" onClick={handleRetry} disabled={retrying}>
                <Icon name="reset" />{retrying ? 'Retrying…' : 'Try again'}
              </button>
            </div>
          )}

          {complete && (
            <div className="rounded-card p-4 bg-success-soft flex items-center gap-2 font-medium text-success">
              <Icon name="check" />Setup complete. Opening the studio…
            </div>
          )}

          <div className="mt-auto">
            <button className="btn-ghost btn-sm -ml-3" aria-expanded={showLogs} onClick={() => setShowLogs((v) => !v)}>
              <Icon name="chevron" size={14} className={showLogs ? 'rotate-90' : ''} />Installation log
            </button>
            {showLogs && (
              <div className="mt-2 card !p-3 h-40 overflow-y-auto font-mono text-xs text-text-secondary">
                {logs.map((line, i) => <div key={i} className="leading-5 break-words">{line}</div>)}
                {logs.length === 0 && <div className="text-text-disabled">No log output yet…</div>}
                <div ref={logsEndRef} />
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

const STEP_ICON: Partial<Record<StepState['status'], { name: IconName; cls: string }>> = {
  done:  { name: 'check', cls: 'text-success' },
  skip:  { name: 'check', cls: 'text-text-disabled' },
  error: { name: 'alert', cls: 'text-error' },
}

function StepRow({ step }: { step: StepState }) {
  const icon = STEP_ICON[step.status]
  const running = step.status === 'running'
  return (
    <li className={`flex items-start gap-3 px-3 py-2 rounded-lg ${running ? 'bg-accent-soft' : ''}`}>
      <span className="w-4 h-5 grid place-items-center shrink-0">
        {running ? <MiniLoader />
          : icon ? <Icon name={icon.name} className={icon.cls} />
          : <span className="w-2 h-2 rounded-full border-[1.5px] border-text-disabled" />}
      </span>
      <div className="min-w-0">
        <div className={`text-[13px] ${running ? 'font-medium' : step.status === 'waiting' ? 'text-text-secondary' : ''}`}>{step.label}</div>
        {step.message && step.status !== 'waiting' && (
          <div className="text-xs text-text-secondary truncate" title={step.message}>{step.message}</div>
        )}
      </div>
    </li>
  )
}

// Dev-mode simulator (no Electron IPC available)
function simulateDev(
  setSteps: React.Dispatch<React.SetStateAction<StepState[]>>,
  setProgress: React.Dispatch<React.SetStateAction<number>>,
  setComplete: React.Dispatch<React.SetStateAction<boolean>>,
  onComplete: () => void,
) {
  const marks: Array<[string, 'done' | 'skip', string]> = [
    ['python_check', 'done',  'Python 3.11.9 ✓'],
    ['gpu_detect',   'skip',  'GPU: RTX 4060 (8 GB)'],
    ['venv',         'skip',  'Virtual environment already exists'],
    ['pytorch',      'skip',  'PyTorch 2.3.0+cu121 already installed'],
    ['deps',         'skip',  'Backend dependencies already installed'],
    ['ffmpeg',       'skip',  'FFmpeg found on PATH'],
    ['ollama',       'skip',  'Ollama found: /usr/bin/ollama'],
    ['llm',          'skip',  'gemma3:4b already installed'],
    ['comfyui',      'skip',  'ComfyUI found at app/runtime/comfyui'],
    ['wan_model',    'skip',  'Wan model already present'],
    ['frontend',     'skip',  'Frontend dependencies already installed'],
  ]
  let i = 0
  const tick = () => {
    if (i >= marks.length) {
      setProgress(100)
      setComplete(true)
      setTimeout(onComplete, 1000)
      return
    }
    const [id, status, message] = marks[i++]
    setSteps((prev) => prev.map((s) => (s.id === id ? { ...s, status, message } : s)))
    setProgress(Math.round((i / marks.length) * 100))
    setTimeout(tick, 80)
  }
  setTimeout(tick, 400)
}
