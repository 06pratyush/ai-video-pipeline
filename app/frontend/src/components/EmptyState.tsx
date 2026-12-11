import Icon, { IconName } from './Icon'

/** What a view shows before it has anything in it. `action` is that view's one featured button. */
export default function EmptyState({ icon, title, body, action, onAction }: {
  icon: IconName; title: string; body: string; action?: string; onAction?: () => void
}) {
  return (
    <div className="flex-1 h-full flex flex-col items-center justify-center text-center gap-3 p-8">
      <span className="grid place-items-center w-14 h-14 rounded-glass bg-accent-soft text-accent">
        <Icon name={icon} size={26} />
      </span>
      <h2 className="text-xl font-semibold">{title}</h2>
      <p className="text-sm text-text-secondary max-w-md break-words">{body}</p>
      {action && <button className="btn-featured mt-2" onClick={onAction}>{action}</button>}
    </div>
  )
}
