import { useModelStore } from '@/stores/modelStore'
import Icon, { IconName } from './Icon'
import Logo from './Logo'

const STEPS: { icon: IconName; title: string; sub: string }[] = [
  { icon: 'script',   title: 'Write or paste your script', sub: 'Any narration text. Two to five sentences work best.' },
  { icon: 'skill',    title: 'Pick a skill',               sub: 'Documentary, Explainer, Product, Cinematic, Short and more.' },
  { icon: 'voice',    title: 'Choose a voice',             sub: 'Eight voices across American and British accents.' },
  { icon: 'ai',       title: 'Generate',                   sub: 'Scenes, voice and the final cut happen on this computer.' },
  { icon: 'download', title: 'Download and share',         sub: 'An MP4, ready for YouTube, Instagram or TikTok.' },
]

export default function OnboardingCard({ onDismiss }: { onDismiss: (dontShow: boolean) => void }) {
  const { systemStatus } = useModelStore()
  const hw = systemStatus?.hardware
  const svc = systemStatus?.services
  const llm = (svc?.ollama.models as Array<{ name: string }> | undefined)?.[0]?.name

  return (
    <div className="drag-region h-full overflow-y-auto flex p-8 animate-fade-in" style={{ background: 'var(--ambient)' }}>
      <div className="glass no-drag m-auto w-[580px] p-8 animate-slide-up">
        <div className="flex items-center gap-4 mb-6">
          <Logo size={52} />
          <div>
            <h2 className="text-xl font-semibold">Welcome to AI Video Studio</h2>
            <p className="text-text-secondary">Make cinematic videos from text, fully on your machine.</p>
          </div>
        </div>

        <ol className="flex flex-col gap-3.5 mb-6">
          {STEPS.map((s) => (
            <li key={s.title} className="flex items-center gap-3.5">
              <span className="grid place-items-center w-9 h-9 rounded-lg bg-accent-soft text-accent shrink-0"><Icon name={s.icon} size={18} /></span>
              <div>
                <div className="font-medium">{s.title}</div>
                <div className="text-xs text-text-secondary">{s.sub}</div>
              </div>
            </li>
          ))}
        </ol>

        <div className="rounded-card border border-border-subtle bg-bg-surface p-4 mb-6 text-[13px] flex flex-col gap-2">
          <div className="card-title mb-0.5">This computer</div>
          <StatusRow label="Ollama" ok={svc?.ollama.running ?? false} detail={svc?.ollama.running ? llm ?? 'ready' : 'not detected'} />
          <StatusRow label="ComfyUI" ok={svc?.comfyui.running ?? false} detail={svc?.comfyui.running ? 'ready' : 'starts with the first render'} />
          {hw && <StatusRow label="Graphics card" ok={hw.vram_total_gb > 0}
            detail={hw.vram_total_gb > 0 ? `${hw.gpu_name} · ${hw.vram_total_gb} GB` : 'no GPU detected'} />}
        </div>

        <div className="flex items-center justify-between">
          <button className="btn-ghost" onClick={() => onDismiss(true)}>Don't show again</button>
          <button className="btn-featured" onClick={() => onDismiss(false)}>Get started</button>
        </div>
      </div>
    </div>
  )
}

function StatusRow({ label, ok, detail }: { label: string; ok: boolean; detail: string }) {
  return (
    <div className="flex items-center gap-2.5">
      <span className={`w-4 grid place-items-center ${ok ? 'text-success' : 'text-text-disabled'}`}>
        {ok ? <Icon name="check" /> : <span className="w-2 h-2 rounded-full border-[1.5px] border-current" />}
      </span>
      <span className="w-28 shrink-0">{label}</span>
      <span className="text-text-secondary truncate">{detail}</span>
    </div>
  )
}
