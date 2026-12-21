import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMeetings } from '../hooks/useMeetings'
import ErrorBanner from '../components/ErrorBanner'
import { Icon, Loading, SectionHeader } from '../components/ui'
import { dayKey, titleCase, toDayKey } from '../lib/format'

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const STYLE = {
  meeting: { kind: 'meeting', chip: 'bg-coral-soft text-coral-deep', icon: 'forum', label: 'Meeting' },
  deadline: { kind: 'deadline', chip: 'bg-role-employee-bg text-role-employee', icon: 'flag', label: 'Task deadline' },
}

interface Entry { key: string; kind: keyof typeof STYLE; text: string; detail: string; meetingId: string; done?: boolean }

export default function CalendarPage() {
  const { meetings, loading, error, refresh } = useMeetings()
  const [month, setMonth] = useState(() => { const now = new Date(); return new Date(now.getFullYear(), now.getMonth(), 1) })
  const today = toDayKey(new Date())

  const byDay = new Map<string, Entry[]>()
  const add = (day: string, entry: Entry) => { if (day) byDay.set(day, [...(byDay.get(day) || []), entry]) }
  for (const m of meetings) add(dayKey(m.date), { key: m.id, kind: 'meeting', text: m.title, detail: m.title, meetingId: m.id })
  for (const m of meetings) {
    for (const t of m.tasks || []) {
      add(dayKey(t.deadline), { key: t.id, kind: 'deadline', text: t.title, detail: `${t.title} · ${titleCase(t.owner_name) || 'Unassigned'}`, meetingId: m.id, done: t.status === 'done' })
    }
  }

  // Whole weeks, Monday first
  const lead = (month.getDay() + 6) % 7
  const length = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate()
  const days = Array.from({ length: Math.ceil((lead + length) / 7) * 7 }, (_, i) => new Date(month.getFullYear(), month.getMonth(), i - lead + 1))
  const monthKey = toDayKey(month).slice(0, 7)
  const monthLabel = month.toLocaleDateString('en-US', { month: 'long', year: 'numeric' })
  const emptyMonth = ![...byDay.keys()].some(k => k.startsWith(monthKey))
  const move = (n: number) => setMonth(new Date(month.getFullYear(), month.getMonth() + n, 1))

  return (
    <div>
      <SectionHeader
        title="Calendar"
        subtitle="Meetings on the day they were held, and task deadlines. Click one to open its meeting."
      />

      <div className="bento p-2 mb-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-1">
          <button type="button" onClick={() => move(-1)} className="btn btn-ghost btn-sm" aria-label="Previous month"><Icon name="chevron_left" size={18} /></button>
          <button type="button" onClick={() => move(1)} className="btn btn-ghost btn-sm" aria-label="Next month"><Icon name="chevron_right" size={18} /></button>
          <button type="button" onClick={() => { const now = new Date(); setMonth(new Date(now.getFullYear(), now.getMonth(), 1)) }} className="btn btn-outline btn-sm ml-1">Today</button>
          <h2 className="text-label-lg text-ink ml-3" aria-live="polite">{monthLabel}</h2>
        </div>
        <div className="flex gap-3 text-[12px] text-ink-2">
          {Object.values(STYLE).map(s => <span key={s.label} className="inline-flex items-center gap-1.5"><span className={`w-2.5 h-2.5 rounded-sm ${s.kind === 'meeting' ? 'bg-coral' : 'bg-role-employee'}`} />{s.label}</span>)}
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={refresh} />}

      {loading ? <Loading label="Loading calendar…" /> : (
        <>
          {emptyMonth && !error && <p role="status" className="text-body-md text-ink-2 mb-3">No meetings or deadlines in {monthLabel}.</p>}
          <div className="bento overflow-x-auto">
            <div className="grid grid-cols-7 min-w-[720px]">
              {WEEKDAYS.map(d => <p key={d} className="text-label-md text-ink-2 px-2 py-2 text-center bg-surface-container-low/60">{d}</p>)}
              {days.map(date => {
                const key = toDayKey(date)
                const inMonth = date.getMonth() === month.getMonth()
                return (
                  <div key={key} data-day={key} className={`min-h-24 min-w-0 border-t border-l border-black/8 p-1.5 ${inMonth ? '' : 'bg-surface-container-low/60'}`}>
                    <p className={`text-label-md mb-1 w-6 h-6 rounded-full flex items-center justify-center ${key === today ? 'bg-action text-white' : inMonth ? 'text-ink' : 'text-ink-3'}`}>{date.getDate()}</p>
                    <ul className="flex flex-col gap-1">
                      {(byDay.get(key) || []).map(e => (
                        <li key={`${e.kind}-${e.key}`}>
                          <Link to={`/meeting/${e.meetingId}`} title={e.detail} aria-label={`${STYLE[e.kind].label}: ${e.detail}`}
                                className={`block truncate rounded-md px-1.5 py-0.5 text-[12px] font-medium hover:opacity-80 ${STYLE[e.kind].chip} ${e.done ? 'line-through opacity-60' : ''}`}>
                            {e.text}
                          </Link>
                        </li>
                      ))}
                    </ul>
                  </div>
                )
              })}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
