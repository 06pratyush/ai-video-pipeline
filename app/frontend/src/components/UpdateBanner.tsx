import { useEffect, useState } from 'react'
import { api, UpdateCheck } from '@/api/backend'
import Icon from './Icon'

const DISMISSED_KEY_PREFIX = 'avs_update_dismissed_'
const CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000  // every 6 hours

export default function UpdateBanner() {
  const [info, setInfo] = useState<UpdateCheck | null>(null)
  const [dismissed, setDismissed] = useState(false)

  const detectPlatform = (): keyof NonNullable<UpdateCheck['downloads']> | null => {
    const ua = navigator.userAgent.toLowerCase()
    if (ua.includes('win')) return 'windows'
    if (ua.includes('mac')) return ua.includes('arm') ? 'macos_arm64' : 'macos_x64'
    if (ua.includes('linux')) return 'linux_appimage'
    return null
  }

  const checkOnce = async () => {
    try {
      const res = await api.updates.check()
      if (!res.available || !res.latest) return
      // Honor per-version dismiss
      if (localStorage.getItem(DISMISSED_KEY_PREFIX + res.latest) === 'true') {
        setDismissed(true)
        return
      }
      setInfo(res)
    } catch {}
  }

  useEffect(() => {
    checkOnce()
    const id = setInterval(checkOnce, CHECK_INTERVAL_MS)
    return () => clearInterval(id)
  }, [])

  if (!info || !info.available || dismissed) return null

  const platform = detectPlatform()
  const downloadUrl = platform && info.downloads?.[platform]

  const handleDismiss = () => {
    if (info.latest) localStorage.setItem(DISMISSED_KEY_PREFIX + info.latest, 'true')
    setDismissed(true)
  }

  return (
    <div role="status" className="bg-accent-soft border-b border-border-subtle px-4 py-2 flex items-center gap-3 text-[13px] shrink-0">
      <Icon name="download" className="text-accent" />
      <span className="font-medium">Update available</span>
      <span className="text-text-secondary">
        v{info.latest?.replace(/^v/, '')} is out. You have v{info.current}.
      </span>
      <span className="flex-1" />
      {info.release_url && (
        <a href={info.release_url} target="_blank" rel="noreferrer" className="btn-ghost btn-sm">Release notes</a>
      )}
      {downloadUrl && (
        <a href={downloadUrl} target="_blank" rel="noreferrer" className="btn-primary btn-sm">Download</a>
      )}
      <button onClick={handleDismiss} className="icon-btn" aria-label="Dismiss for this version"><Icon name="close" /></button>
    </div>
  )
}
