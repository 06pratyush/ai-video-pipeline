import { useEffect, useState } from 'react'
import { useActiveProject, useProjectStore } from '@/stores/projectStore'
import { Character } from '@/api/backend'
import Icon from './Icon'

/**
 * Who recurs in this film, and who is in each shot.
 *
 * Until now the app had nowhere to say this, which is why reference-based keyframes were
 * unreachable from it: with no declared characters the backend degrades to FLUX schnell
 * and draws every scene independently, so a face changes from shot to shot. Declaring a
 * character gets it one character sheet, drawn once, and every scene that casts it is
 * composed from that sheet instead of from scratch.
 *
 * A key is a file name on disk (refs/<key>.png), so it is restricted here to the same
 * shape the backend enforces rather than being rejected after a render has started.
 */
const KEY_RE = /^[a-z0-9_-]{1,40}$/

export default function CharactersPanel() {
  const project = useActiveProject()
  const { updateProject, scenes, fetchScenes, updateScene } = useProjectStore()

  const [newKey, setNewKey] = useState('')
  const [newDescription, setNewDescription] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (project) fetchScenes(project.id)
  }, [project?.id])

  if (!project) return null

  const characters = project.characters ?? {}
  const keys = Object.keys(characters)
  const rows = scenes[project.id] ?? []

  const save = async (next: Record<string, Character>) => {
    setBusy(true)
    setError('')
    try {
      await updateProject(project.id, { characters: next })
    } catch (e) {
      setError(String(e))
    } finally {
      setBusy(false)
    }
  }

  const add = async () => {
    const key = newKey.trim().toLowerCase()
    if (!KEY_RE.test(key)) {
      setError('A name must be 1–40 characters of a–z, 0–9, underscore or hyphen.')
      return
    }
    if (characters[key]) {
      setError(`There is already a character called "${key}".`)
      return
    }
    if (!newDescription.trim()) {
      setError('Describe the character — this is the text the sheet is drawn from.')
      return
    }
    // A fixed seed per character is half of what keeps them looking the same.
    const seed = 7 + keys.length * 13
    await save({ ...characters, [key]: { description: newDescription.trim(), seed } })
    setNewKey('')
    setNewDescription('')
  }

  const remove = async (key: string) => {
    const next = { ...characters }
    delete next[key]
    await save(next)
    // A cast entry pointing at a character that no longer exists is dropped by the
    // backend anyway; clearing it here keeps the UI honest about what will render.
    for (const scene of rows) {
      if ((scene.cast ?? []).includes(key)) {
        await updateScene(project.id, scene.id,
          { cast: (scene.cast ?? []).filter((k) => k !== key) })
      }
    }
  }

  const describe = async (key: string, description: string) => {
    await save({ ...characters, [key]: { ...characters[key], description } })
  }

  const toggleCast = async (sceneId: string, current: string[], key: string) => {
    const next = current.includes(key)
      ? current.filter((k) => k !== key)
      : [...current, key]
    await updateScene(project.id, sceneId, { cast: next })
  }

  return (
    <div className="px-8 py-6 overflow-y-auto h-full flex flex-col gap-6">
      <section aria-label="Characters" className="card shrink-0">
        <h2 className="card-title">Characters</h2>
        <p className="text-[13px] text-text-secondary max-w-[72ch] mt-1 mb-4">
          Anyone who appears in more than one shot. Each gets a character sheet drawn once,
          and every scene they are cast in is composed from it. With no characters declared,
          each scene is drawn independently and faces drift between shots.
        </p>

        <div className="flex flex-col gap-3">
          {keys.map((key) => (
            <div key={key} className="flex items-start gap-3">
              <span className="badge-info font-mono shrink-0 max-w-[120px] mt-2" title={key}>
                <Icon name="cast" size={12} /><span className="truncate">{key}</span>
              </span>
              <textarea
                className="input flex-1 min-h-[3.5rem]"
                defaultValue={characters[key].description}
                onBlur={(e) => {
                  if (e.target.value.trim() &&
                      e.target.value !== characters[key].description) {
                    describe(key, e.target.value.trim())
                  }
                }}
                aria-label={`Description of ${key}`}
              />
              <button className="icon-btn icon-btn-danger mt-1" aria-label={`Remove ${key}`}
                onClick={() => remove(key)} disabled={busy}><Icon name="trash" /></button>
            </div>
          ))}
        </div>

        <div className={`flex items-center gap-2 ${keys.length ? 'mt-4 pt-4 border-t border-border-subtle' : ''}`}>
          <input className="input h-10 !w-36 shrink-0 font-mono" placeholder="name" value={newKey}
            onChange={(e) => setNewKey(e.target.value)} aria-label="Character name" />
          <input className="input h-10 flex-1" placeholder="an old man with a white beard, brown robe, rope belt"
            value={newDescription} onChange={(e) => setNewDescription(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') add() }} aria-label="Character description" />
          <button className="btn-primary" onClick={add} disabled={busy}><Icon name="plus" />Add</button>
        </div>
        {error && <p role="alert" className="text-xs text-error mt-2">{error}</p>}
      </section>

      {keys.length > 0 && (
        <section aria-label="Who is in each shot" className="card shrink-0">
          <h2 className="card-title">Who is in each shot</h2>
          <p className="text-[13px] text-text-secondary max-w-[72ch] mt-1 mb-4">
            Casting two or three characters in one scene puts their sheets side by side in a
            single reference, with the prompt naming each by position so the model keeps them
            apart. A scene with nobody cast is drawn on its own.
          </p>
          {rows.length === 0 && (
            <p className="text-text-secondary">No scenes yet. They appear once a render has made the shot list.</p>
          )}
          <div className="flex flex-col divide-y divide-border-subtle">
            {rows.map((scene) => {
              const cast = scene.cast ?? []
              return (
                <div key={scene.id} className="flex items-start gap-3 py-2.5">
                  <span className="font-mono text-xs text-text-secondary shrink-0 w-6 mt-0.5">
                    {String(scene.index + 1).padStart(2, '0')}
                  </span>
                  <div className="flex-1 min-w-0">
                    <p className="text-[13px] truncate" title={scene.prompt ?? ''}>
                      {scene.prompt || '(no prompt yet)'}
                    </p>
                    <div className="flex flex-wrap items-center gap-1.5 mt-1.5">
                      {keys.map((key) => {
                        const on = cast.includes(key)
                        return (
                          <button key={key} onClick={() => toggleCast(scene.id, cast, key)} aria-pressed={on}
                            className={`badge font-mono border transition-colors ${on
                              ? 'border-accent bg-accent-soft text-text-primary'
                              : 'border-border-subtle text-text-secondary hover:border-border-strong'}`}>
                            {on && <Icon name="check" size={12} />}{key}
                          </button>
                        )
                      })}
                      {cast.length > 3 && (
                        <span className="text-xs text-warning">only the first three reach the reference</span>
                      )}
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
        </section>
      )}
    </div>
  )
}
