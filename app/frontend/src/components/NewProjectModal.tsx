import { useState } from 'react'
import { useProjectStore } from '@/stores/projectStore'
import Modal from './Modal'

export default function NewProjectModal({ onClose }: { onClose: () => void }) {
  const { createProject, setActiveProject } = useProjectStore()
  const [name,   setName]   = useState('')
  const [topic,  setTopic]  = useState('')
  const [saving, setSaving] = useState(false)
  const [error,  setError]  = useState('')

  const submit = async () => {
    const n = name.trim()
    const t = topic.trim()
    if (!n || !t) {
      setError('Name and topic are required.')
      return
    }
    const name_ = n
    const topic_ = t
    setSaving(true)
    try {
      const project = await createProject({ name: name_, topic: topic_, script: '' })
      setActiveProject(project.id)
      onClose()
    } catch (e) {
      setError(String(e))
      setSaving(false)
    }
  }

  return (
    <Modal title="New project" width="max-w-md" onClose={onClose}
      footer={<>
        <button className="btn-ghost" onClick={onClose}>Cancel</button>
        <button className="btn-primary" onClick={submit} disabled={saving}>
          {saving ? 'Creating…' : 'Create project'}
        </button>
      </>}>
      <form className="flex flex-col gap-4" onSubmit={(e) => { e.preventDefault(); submit() }}>
        <label className="field-label flex flex-col gap-1">Project name
          <input className="input" placeholder="My first video" value={name}
            onChange={(e) => setName(e.target.value)} autoFocus />
        </label>
        <label className="field-label flex flex-col gap-1">Topic / file label
          <input className="input" placeholder="quantum-computing" value={topic}
            onChange={(e) => setTopic(e.target.value.replace(/\s+/g, '-').toLowerCase())} />
        </label>
        {error && <p role="alert" className="text-xs text-error">{error}</p>}
        {/* Lets Enter submit from either field. */}
        <button type="submit" className="hidden" />
      </form>
    </Modal>
  )
}
