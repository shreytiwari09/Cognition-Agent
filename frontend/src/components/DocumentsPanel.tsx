import { useCallback, useEffect, useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { createTextDocument, deleteDocument, getDocument, listDocuments, updateDocument, uploadDocument } from '../api'
import { useToast } from '../contexts/ToastContext'
import ErrorBanner from './ErrorBanner'
import { Chip, EmptyState, Icon, Loading, Spinner } from './ui'
import { detailMessage, httpStatus } from '../lib/errors'
import { dateTime } from '../lib/format'
import type { CompanyDocument, CompanyDocumentDetail } from '../types'

const MAX_BYTES = 5 * 1024 * 1024
const MAX_CHARS = 200_000
const TYPES = ['.pdf', '.docx', '.txt', '.md']

// A new document (doc is null) or the saved name and text of an existing one
function TextEditor({ doc, onCancel, onSaved }: { doc: CompanyDocumentDetail | null; onCancel: () => void; onSaved: () => void }) {
  const { toast } = useToast()
  const [name, setName] = useState(doc?.name ?? '')
  const [text, setText] = useState(doc?.text ?? '')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!name.trim() || !text.trim()) { setError('A name and some text are both needed.'); return }
    if (text.length > MAX_CHARS) { setError(`The text is too long. The limit is ${MAX_CHARS.toLocaleString('en-US')} characters.`); return }
    setSaving(true)
    setError('')
    try {
      const res = doc ? await updateDocument(doc.id, { name: name.trim(), text }) : await createTextDocument(name.trim(), text)
      if (res.data.status === 'failed') toast(res.data.error || 'Saved, but the agent cannot use it yet.', 'warning')
      else toast(doc ? 'Document saved.' : 'Document added.', 'success')
      onSaved()
    } catch (err) {
      setError(detailMessage(err, 'Could not save this document. Try again.'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <form onSubmit={submit} aria-label={doc ? 'Edit document' : 'Paste text'} className="bento p-6 mb-5 anim-fade-up">
      <p className="text-headline-sm text-ink mb-4">{doc ? `Edit “${doc.name}”` : 'Paste text'}</p>
      <label className="flex flex-col gap-1.5">
        <span className="eyebrow text-ink-2">Name</span>
        <input className="field" value={name} onChange={e => setName(e.target.value)} placeholder="e.g. Product handbook" />
      </label>
      <label className="flex flex-col gap-1.5 mt-4">
        <span className="eyebrow text-ink-2">Text <span className="normal-case tracking-normal font-medium text-ink-3">· {text.length.toLocaleString('en-US')} of {MAX_CHARS.toLocaleString('en-US')}</span></span>
        <textarea className="field min-h-[220px] resize-y leading-relaxed" value={text} onChange={e => setText(e.target.value)} />
      </label>
      {error && <p role="alert" className="mt-4 rounded-2xl bg-overdue-bg text-overdue px-4 py-3 text-body-sm">{error}</p>}
      <div className="flex justify-end gap-2.5 mt-5">
        <button type="button" onClick={onCancel} className="btn btn-secondary">Cancel</button>
        <button type="submit" disabled={saving} className="btn btn-primary">
          {saving ? <Spinner size={14} /> : <Icon name="check" size={18} />}{saving ? 'Saving…' : 'Save document'}
        </button>
      </div>
    </form>
  )
}

export default function DocumentsPanel() {
  const { toast } = useToast()
  const [docs, setDocs] = useState<CompanyDocument[] | null>(null)
  const [error, setError] = useState('')
  const [uploading, setUploading] = useState(false)
  const [editor, setEditor] = useState<{ doc: CompanyDocumentDetail | null } | null>(null)
  const [opened, setOpened] = useState<CompanyDocumentDetail | null>(null)
  const [pendingId, setPendingId] = useState('')

  const load = useCallback(async () => {
    try {
      const res = await listDocuments()
      setDocs(res.data.items)
      setError('')
    } catch (err) {
      setError(detailMessage(err, 'Could not load your documents.'))
    }
  }, [])

  useEffect(() => { void load() }, [load])

  async function pickFile(e: ChangeEvent<HTMLInputElement>) {
    const input = e.target
    const file = input.files?.[0]
    input.value = ''   // so the same file can be picked again after a failure
    if (!file) return
    if (!TYPES.some(t => file.name.toLowerCase().endsWith(t))) return toast('Choose a PDF, Word, TXT or Markdown file.', 'warning')
    if (file.size > MAX_BYTES) return toast('That file is larger than 5 MB.', 'warning')
    setUploading(true)
    try {
      const res = await uploadDocument(file)
      if (res.data.status === 'failed') toast(res.data.error || 'Uploaded, but the agent cannot use it yet.', 'warning')
      else toast(`“${res.data.name}” added.`, 'success')
      await load()
    } catch (err) {
      toast(detailMessage(err, 'Could not upload this file.'), 'error')
    } finally {
      setUploading(false)
    }
  }

  async function fetchText(doc: CompanyDocument, then: (full: CompanyDocumentDetail) => void) {
    setPendingId(doc.id)
    try {
      then((await getDocument(doc.id)).data)
    } catch (err) {
      toast(detailMessage(err, 'Could not open this document.'), 'error')
      if (httpStatus(err) === 404) void load()
    } finally {
      setPendingId('')
    }
  }

  async function remove(doc: CompanyDocument) {
    if (!confirm(`Delete “${doc.name}”? The agent will stop using it.`)) return
    try {
      await deleteDocument(doc.id)
      toast('Document deleted.', 'success')
    } catch (err) {
      if (httpStatus(err) !== 404) return toast(detailMessage(err, 'Could not delete this document.'), 'error')
      toast('This document was already deleted. The list is up to date now.', 'info')
    }
    if (opened?.id === doc.id) setOpened(null)
    if (editor?.doc?.id === doc.id) setEditor(null)
    await load()
  }

  return (
    <div>
      <p className="text-body-md text-ink-2 mb-4">Upload handbooks, product notes or anything else about your company. The agent reads the parts that match each meeting.</p>
      <div className="flex flex-wrap items-center gap-2.5 mb-5">
        <label className={`btn btn-primary focus-within:ring-2 focus-within:ring-coral ${uploading ? 'opacity-50' : 'cursor-pointer'}`}>
          {uploading ? <Spinner size={14} /> : <Icon name="upload_file" size={18} />}{uploading ? 'Uploading…' : 'Upload file'}
          <input type="file" className="sr-only" aria-label="Upload file" accept={TYPES.join(',')} disabled={uploading} onChange={pickFile} />
        </label>
        <button type="button" onClick={() => { setEditor({ doc: null }); setOpened(null) }} className="btn btn-secondary"><Icon name="edit_note" size={18} />Paste text</button>
        <span className="text-body-sm text-ink-3">PDF, Word, TXT or Markdown, up to 5 MB</span>
      </div>

      {editor && <TextEditor key={editor.doc?.id ?? 'new'} doc={editor.doc} onCancel={() => setEditor(null)} onSaved={() => { setEditor(null); void load() }} />}

      {error && <ErrorBanner message={error} onRetry={() => void load()} />}

      {docs === null ? (error ? null : <Loading label="Loading documents…" />) : docs.length === 0 ? (
        <EmptyState icon="description" title="No documents yet" text="Upload a file or paste text, so the agent knows your company." />
      ) : (
        <ul className="bento divide-y divide-surface-container overflow-hidden">
          {docs.map(d => (
            <li key={d.id} className="px-5 py-4">
              <div className="flex flex-col sm:flex-row sm:items-center gap-3">
                <div className="flex-1 min-w-0">
                  <p className="text-label-lg text-ink break-words">{d.name}</p>
                  <div className="flex flex-wrap items-center gap-2 mt-1.5">
                    <Chip tone={d.status === 'ready' ? 'done' : 'overdue'} dot>{d.status === 'ready' ? 'Ready for the agent' : 'Failed'}</Chip>
                    <span className="text-body-sm text-ink-2">{[d.source === 'file' ? 'File' : 'Pasted text', `${d.chars.toLocaleString('en-US')} characters`, dateTime(d.updated_at || d.created_at)].filter(Boolean).join(' · ')}</span>
                  </div>
                  {d.error && <p className="text-body-sm text-overdue mt-1">{d.error}</p>}
                </div>
                <div className="flex gap-1 shrink-0">
                  <button type="button" className="btn btn-ghost btn-sm" disabled={pendingId === d.id} aria-expanded={opened?.id === d.id} aria-label={`${opened?.id === d.id ? 'Close' : 'Open'} ${d.name}`}
                          onClick={() => opened?.id === d.id ? setOpened(null) : void fetchText(d, setOpened)}>
                    <Icon name="visibility" size={16} />{opened?.id === d.id ? 'Close' : 'Open'}
                  </button>
                  <button type="button" className="btn btn-ghost btn-sm" disabled={pendingId === d.id} aria-label={`Edit ${d.name}`}
                          onClick={() => void fetchText(d, full => { setOpened(null); setEditor({ doc: full }) })}>
                    <Icon name="edit" size={16} />Edit
                  </button>
                  <button type="button" className="btn btn-ghost btn-sm text-overdue" aria-label={`Delete ${d.name}`} onClick={() => void remove(d)}>
                    <Icon name="delete" size={16} />Delete
                  </button>
                </div>
              </div>
              {opened?.id === d.id && (
                <pre className="tile mt-3 p-4 text-body-sm text-ink-2 whitespace-pre-wrap break-words max-h-[50vh] overflow-y-auto font-sans">{opened.text || 'No text could be read from this document.'}</pre>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
