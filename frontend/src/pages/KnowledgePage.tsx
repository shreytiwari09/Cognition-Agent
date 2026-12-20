import { useCallback, useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { bulkKnowledge, createKnowledge, deleteKnowledge, deleteLesson, listKnowledge, listLessons, updateKnowledge } from '../api'
import { useAuth } from '../contexts/AuthContext'
import { useToast } from '../contexts/ToastContext'
import DocumentsPanel from '../components/DocumentsPanel'
import { Chip, EmptyState, Icon, Loading, SectionHeader, Segmented, Spinner } from '../components/ui'
import { detailMessage, httpStatus } from '../lib/errors'
import { dateTime } from '../lib/format'
import { useDocumentTitle } from '../lib/pageMeta'
import type { KnowledgeBulkResult, KnowledgeItem, KnowledgeKind, Lesson, LessonKind, Tone } from '../types'

type Tab = 'documents' | 'glossary' | 'lessons'

const KIND_OPTIONS: { value: KnowledgeKind; label: string }[] = [
  { value: 'acronym', label: 'Acronym' },
  { value: 'project', label: 'Project' },
  { value: 'client', label: 'Client' },
  { value: 'person_area', label: 'Person or area' },
  { value: 'other', label: 'Other' },
]
const KIND_LABEL = Object.fromEntries(KIND_OPTIONS.map(o => [o.value, o.label])) as Record<KnowledgeKind, string>
const KIND_TONE: Record<KnowledgeKind, Tone> = { acronym: 'coral', project: 'info', client: 'done', person_area: 'pending', other: 'outline' }

const LESSON_LABEL: Record<LessonKind, string> = { ownership: 'Ownership', deadline: 'Deadline', scope: 'Scope', other: 'Other' }
const LESSON_TONE: Record<LessonKind, Tone> = { ownership: 'coral', deadline: 'pending', scope: 'info', other: 'outline' }

interface TermForm { term: string; kind: KnowledgeKind; meaning: string; aliases: string }
const EMPTY_FORM: TermForm = { term: '', kind: 'acronym', meaning: '', aliases: '' }

const splitAliases = (text: string) => text.split(',').map(a => a.trim()).filter(Boolean)

function TermEditor({ initial, editing, onCancel, onSaved }: {
  initial: TermForm
  editing: KnowledgeItem | null
  onCancel: () => void
  onSaved: () => void
}) {
  const { toast } = useToast()
  const [form, setForm] = useState(initial)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!form.term.trim() || !form.meaning.trim()) { setError('A term and its meaning are both needed.'); return }
    setSaving(true)
    setError('')
    const body = { kind: form.kind, term: form.term.trim(), meaning: form.meaning.trim(), aliases: splitAliases(form.aliases) }
    try {
      if (editing) await updateKnowledge(editing.key, body)
      else await createKnowledge(body)
      toast(editing ? 'Term updated.' : 'Term added to company knowledge.', 'success')
      onSaved()
    } catch (err) {
      setError(detailMessage(err, 'Could not save this term. Try again.'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <form onSubmit={submit} aria-label={editing ? 'Edit term' : 'Add term'} className="bento p-6 mb-5 anim-fade-up">
      <p className="text-headline-sm text-ink mb-4">{editing ? `Edit “${editing.term}”` : 'Add a term'}</p>
      <div className="grid grid-cols-1 md:grid-cols-[1fr_200px] gap-4">
        <label className="flex flex-col gap-1.5">
          <span className="eyebrow text-ink-2">Term</span>
          <input className="field" value={form.term} onChange={e => setForm({ ...form, term: e.target.value })} placeholder="e.g. BMS" />
        </label>
        <label className="flex flex-col gap-1.5">
          <span className="eyebrow text-ink-2">Kind</span>
          <select className="field" value={form.kind} onChange={e => setForm({ ...form, kind: e.target.value as KnowledgeKind })}>
            {KIND_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
      </div>
      <label className="flex flex-col gap-1.5 mt-4">
        <span className="eyebrow text-ink-2">Meaning</span>
        <textarea className="field min-h-[80px] resize-y" value={form.meaning} onChange={e => setForm({ ...form, meaning: e.target.value })}
                  placeholder="Billing Management System, the team that owns invoices" />
      </label>
      <label className="flex flex-col gap-1.5 mt-4">
        <span className="eyebrow text-ink-2">Aliases <span className="normal-case tracking-normal font-medium text-ink-3">· other ways people say it, comma-separated</span></span>
        <input className="field" value={form.aliases} onChange={e => setForm({ ...form, aliases: e.target.value })} placeholder="billing system, B.M.S." />
      </label>
      {error && <p role="alert" className="mt-4 rounded-2xl bg-overdue-bg text-overdue px-4 py-3 text-body-sm">{error}</p>}
      <div className="flex justify-end gap-2.5 mt-5">
        <button type="button" onClick={onCancel} className="btn btn-secondary">Cancel</button>
        <button type="submit" disabled={saving} className="btn btn-primary">
          <Icon name={saving ? 'progress_activity' : 'check'} size={18} className={saving ? 'anim-spin' : ''} />
          {saving ? 'Saving…' : editing ? 'Save changes' : 'Add term'}
        </button>
      </div>
    </form>
  )
}

function BulkPaste({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<KnowledgeBulkResult | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!text.trim()) { setError('Paste at least one line.'); return }
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const res = await bulkKnowledge(text)
      setResult(res.data)
      if (res.data.created > 0) { setText(res.data.skipped.join('\n')); onDone() }
    } catch (err) {
      setError(detailMessage(err, 'Could not import these lines. Try again.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} aria-label="Bulk paste" className="bento p-6 mb-5 anim-fade-up">
      <p className="text-headline-sm text-ink">Bulk paste</p>
      <p className="text-body-sm text-ink-2 mt-1 mb-4">One term per line, written as <code className="font-semibold text-ink">TERM: meaning</code> or <code className="font-semibold text-ink">TERM - meaning</code>.</p>
      <textarea className="field min-h-[140px] resize-y font-mono text-[13px]" aria-label="Terms to import" value={text} onChange={e => setText(e.target.value)}
                placeholder={'BMS: Billing Management System\nOrion - the 2025 mobile rewrite'} />
      {error && <p role="alert" className="mt-4 rounded-2xl bg-overdue-bg text-overdue px-4 py-3 text-body-sm">{error}</p>}
      {result && (
        <div role="status" className="mt-4 rounded-2xl bg-surface-container-low px-4 py-3 text-body-sm">
          <p className="text-ink">
            <b>{result.created}</b> {result.created === 1 ? 'term' : 'terms'} created
            {result.skipped.length > 0 && <>, <b>{result.skipped.length}</b> {result.skipped.length === 1 ? 'line' : 'lines'} skipped</>}.
          </p>
          {result.skipped.length > 0 && (
            <>
              <p className="text-ink-2 mt-2">Skipped lines are left in the box so you can fix them (a line needs a term, a separator and a meaning, and the term must be new):</p>
              <ul className="mt-1.5 list-disc pl-5 text-ink-2">{result.skipped.map((line, i) => <li key={i}>{line}</li>)}</ul>
            </>
          )}
        </div>
      )}
      <div className="flex justify-end gap-2.5 mt-5">
        <button type="button" onClick={onClose} className="btn btn-secondary">Close</button>
        <button type="submit" disabled={busy} className="btn btn-primary">
          <Icon name={busy ? 'progress_activity' : 'playlist_add'} size={18} className={busy ? 'anim-spin' : ''} />
          {busy ? 'Importing…' : 'Import terms'}
        </button>
      </div>
    </form>
  )
}

function TermRow({ item, canWrite, onEdit, onDelete }: { item: KnowledgeItem; canWrite: boolean; onEdit: () => void; onDelete: () => void }) {
  return (
    <li className="px-5 py-4 flex flex-col sm:flex-row sm:items-start gap-3 sm:gap-5">
      <div className="sm:w-52 shrink-0">
        <p className="text-label-lg text-ink break-words">{item.term}</p>
        <div className="flex flex-wrap gap-1.5 mt-1.5">
          <Chip tone={KIND_TONE[item.kind] || 'outline'}>{KIND_LABEL[item.kind] || item.kind}</Chip>
          <Chip tone={item.source === 'learned' ? 'coral' : 'outline'}>
            {item.source === 'learned' && <Icon name="school" size={12} />}{item.source === 'learned' ? 'Learned' : 'Manual'}
          </Chip>
        </div>
      </div>
      <div className="flex-1 min-w-0">
        <p className="text-body-md text-ink">{item.meaning}</p>
        {item.aliases.length > 0 && <p className="text-body-sm text-ink-2 mt-1">Also called: {item.aliases.join(', ')}</p>}
      </div>
      {canWrite && (
        <div className="flex gap-1 shrink-0">
          <button onClick={onEdit} className="btn btn-ghost btn-sm" aria-label={`Edit ${item.term}`}><Icon name="edit" size={16} />Edit</button>
          <button onClick={onDelete} className="btn btn-ghost btn-sm text-overdue" aria-label={`Delete ${item.term}`}><Icon name="delete" size={16} />Delete</button>
        </div>
      )}
    </li>
  )
}

function LessonRow({ lesson, canWrite, onDelete }: { lesson: Lesson; canWrite: boolean; onDelete: () => void }) {
  return (
    <li className="px-5 py-4 flex flex-col sm:flex-row sm:items-start gap-3 sm:gap-5">
      <div className="flex-1 min-w-0">
        <p className="text-body-md text-ink">{lesson.text}</p>
        <div className="flex flex-wrap items-center gap-2 mt-2">
          <Chip tone={LESSON_TONE[lesson.kind] || 'outline'}>{LESSON_LABEL[lesson.kind] || lesson.kind}</Chip>
          {lesson.source_meeting_id && (
            <Link to={`/meeting/${lesson.source_meeting_id}`} className="text-label-md text-coral-deep hover:underline inline-flex items-center gap-1">
              <Icon name="forum" size={14} />From a meeting
            </Link>
          )}
          {lesson.created_at && <span className="text-body-sm text-ink-2">{dateTime(lesson.created_at)}</span>}
        </div>
      </div>
      {canWrite && (
        <button onClick={onDelete} className="btn btn-ghost btn-sm text-overdue shrink-0" aria-label={`Delete lesson: ${lesson.text}`}><Icon name="delete" size={16} />Delete</button>
      )}
    </li>
  )
}

export default function KnowledgePage() {
  const { userProfile } = useAuth()
  const { toast } = useToast()
  const canWrite = userProfile?.role === 'pm' || userProfile?.role === 'manager'
  const title = canWrite ? 'Company info' : 'Company knowledge'
  useDocumentTitle(title)

  // Documents are for owners and managers; everyone else starts on the glossary
  const [params, setParams] = useSearchParams()
  const asked = params.get('tab')
  const tab: Tab = asked === 'lessons' || asked === 'glossary' ? asked : canWrite ? 'documents' : 'glossary'
  const setTab = (next: Tab) => setParams({ tab: next }, { replace: true })
  const [items, setItems] = useState<KnowledgeItem[]>([])
  const [lessons, setLessons] = useState<Lesson[]>([])
  const [loading, setLoading] = useState(true)
  // True once the glossary has loaded at least once: until then there is nothing to add to
  const [loaded, setLoaded] = useState(false)
  const [reloading, setReloading] = useState(false)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [editor, setEditor] = useState<{ item: KnowledgeItem | null } | null>(null)
  const [bulkOpen, setBulkOpen] = useState(false)

  const load = useCallback(async () => {
    setReloading(true)   // the old error stays up (with a pending Retry) until the new answer is in
    try {
      const [k, l] = await Promise.all([listKnowledge(), listLessons()])
      setItems(k.data.items)
      setLessons(l.data.items)
      setLoaded(true)
      setError('')
    } catch (err) {
      setError(detailMessage(err, 'Could not load company knowledge.'))
    } finally {
      setLoading(false)
      setReloading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  const shown = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return items
    return items.filter(i => [i.term, i.meaning, ...i.aliases].some(t => t.toLowerCase().includes(q)))
  }, [items, search])

  // A rename changes the entry's key and its aliases move with it, so the list is read again instead of patched by key
  function saved() {
    setEditor(null)
    void load()
  }

  async function removeTerm(item: KnowledgeItem) {
    if (!confirm(`Delete “${item.term}” from company knowledge?`)) return
    try {
      await deleteKnowledge(item.key)
      setItems(prev => prev.filter(p => p.key !== item.key))
      toast('Term deleted.', 'success')
    } catch (err) {
      if (httpStatus(err) === 404) { toast('This term was already deleted. The list is up to date now.', 'info'); void load(); return }
      toast(detailMessage(err, 'Could not delete this term.'), 'error')
    }
  }

  async function removeLesson(lesson: Lesson) {
    if (!confirm('Delete this lesson? The agent will stop applying it.')) return
    try {
      await deleteLesson(lesson.key)
      setLessons(prev => prev.filter(p => p.key !== lesson.key))
      toast('Lesson deleted.', 'success')
    } catch (err) {
      if (httpStatus(err) === 404) { toast('This lesson was already deleted. The list is up to date now.', 'info'); void load(); return }
      toast(detailMessage(err, 'Could not delete this lesson.'), 'error')
    }
  }

  const editorInitial: TermForm = editor?.item
    ? { term: editor.item.term, kind: editor.item.kind, meaning: editor.item.meaning, aliases: editor.item.aliases.join(', ') }
    : EMPTY_FORM

  return (
    <div>
      <SectionHeader
        eyebrow={<><Icon name="menu_book" size={15} />Company memory</>}
        title={title}
        subtitle="What the agent knows about your company, so shorthand and past corrections do not trip it up."
        actions={canWrite && tab === 'glossary' && loaded ? <>
          <button onClick={() => { setBulkOpen(!bulkOpen); setEditor(null) }} className="btn btn-secondary"><Icon name="playlist_add" size={18} />Bulk paste</button>
          <button onClick={() => { setEditor({ item: null }); setBulkOpen(false) }} className="btn btn-primary"><Icon name="add" size={18} />Add term</button>
        </> : undefined}
      />

      <div className="bento p-2 mb-6 flex flex-col md:flex-row md:items-center justify-between gap-2">
        <Segmented<Tab>
          value={tab} onChange={setTab} className="overflow-x-auto no-scrollbar"
          options={[
            ...(canWrite ? [{ value: 'documents' as const, label: 'Documents' }] : []),
            { value: 'glossary', label: 'Glossary', count: items.length },
            { value: 'lessons', label: 'Learned lessons', count: lessons.length },
          ]}
        />
        {tab === 'glossary' && (
          <div className="relative md:w-80">
            <Icon name="search" size={18} className="absolute left-4 top-1/2 -translate-y-1/2 text-ink-3" />
            <input className="field pl-11" aria-label="Search the glossary" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search terms, meanings, aliases…" />
          </div>
        )}
      </div>

      {!canWrite && (
        <p className="rounded-2xl bg-surface-container-low text-ink-2 px-5 py-3 mb-6 text-body-sm flex items-center gap-2">
          <Icon name="lock" size={16} />You can read the company knowledge. Owners and managers keep it up to date.
        </p>
      )}

      {error && tab !== 'documents' && (
        <div role="alert" className="rounded-2xl bg-overdue-bg text-overdue px-5 py-3 mb-6 text-body-md flex items-center gap-3">
          <Icon name="error" size={18} /><span className="flex-1">{error}</span>
          <button onClick={load} disabled={reloading} aria-busy={reloading} className="btn btn-sm btn-outline">
            {reloading && <Spinner size={14} />}{reloading ? 'Retrying…' : 'Retry'}
          </button>
        </div>
      )}

      {tab === 'documents' ? <DocumentsPanel /> : loading || (!loaded && !error) ? <Loading label="Loading company knowledge…" /> : tab === 'glossary' ? (
        <>
          <p className="text-body-md text-ink-2 mb-5">The agent looks these up when a meeting uses company shorthand.</p>
          {canWrite && editor && (
            <TermEditor key={editor.item?.key ?? 'new'} initial={editorInitial} editing={editor.item} onCancel={() => setEditor(null)} onSaved={saved} />
          )}
          {/* Stays mounted when a reload fails, so the import result and the skipped lines are not lost */}
          {canWrite && bulkOpen && <BulkPaste onClose={() => setBulkOpen(false)} onDone={load} />}
          {error ? null : items.length === 0 ? (
            <EmptyState icon="menu_book" title="No company terms yet"
                        text={canWrite ? 'Add the acronyms, projects and clients your team talks about, so the agent understands them.' : 'Your owner or manager has not added any terms yet.'} />
          ) : shown.length === 0 ? (
            <EmptyState icon="search_off" title="No terms match your search"
                        action={<button className="btn btn-secondary" onClick={() => setSearch('')}>Clear search</button>} />
          ) : (
            <ul className="bento divide-y divide-surface-container overflow-hidden">
              {shown.map(item => <TermRow key={item.key} item={item} canWrite={canWrite}
                                          onEdit={() => { setEditor({ item }); setBulkOpen(false) }} onDelete={() => removeTerm(item)} />)}
            </ul>
          )}
        </>
      ) : (
        <>
          <p className="text-body-md text-ink-2 mb-5">Corrections you made when approving or rejecting the agent’s plans. The agent applies them in later meetings.</p>
          {error ? null : lessons.length === 0 ? (
            <EmptyState icon="school" title="No lessons yet"
                        text="When you edit or reject one of the agent’s proposed actions and give a reason, the agent can remember it as a lesson. Lessons you teach it show up here." />
          ) : (
            <ul className="bento divide-y divide-surface-container overflow-hidden">
              {lessons.map(l => <LessonRow key={l.key} lesson={l} canWrite={canWrite} onDelete={() => removeLesson(l)} />)}
            </ul>
          )}
        </>
      )}
    </div>
  )
}
