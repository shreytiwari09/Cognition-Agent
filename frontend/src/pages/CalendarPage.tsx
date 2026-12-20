import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMeetings } from '../hooks/useMeetings'
import ErrorBanner from '../components/ErrorBanner'
import { Icon, Loading, SectionHeader } from '../components/ui'
import { dayKey, titleCase, toDayKey } from '../lib/format'

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const STYLE = {
  meeting: { chip: 'bg-coral-soft text-coral-deep', icon: 'forum', label: 'Meeting' },
  deadline: { chip: 'bg-role-employee-bg text-role-employee', icon: 'flag', label: 'Task deadline' },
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
        eyebrow={<><Icon name="calendar_month" size={15} />Month view</>}
        title="Calendar"
        subtitle="Meetings on the day they were held, and task deadlines. Click one to open its meeting."
        actions={<>
          <button type="button" onClick={() => move(-1)} className="btn btn-secondary" aria-label="Previous month"><Icon name="chevron_left" size={18} /></button>
          <button type="button" onClick={() => { const now = new Date(); setMonth(new Date(now.getFullYear(), now.getMonth(), 1)) }} className="btn btn-secondary">Today</button>
          <button type="button" onClick={() => move(1)} className="btn btn-secondary" aria-label="Next month"><Icon name="chevron_right" size={18} /></button>
        </>}
      />

      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <h2 className="text-headline-md text-ink" aria-live="polite">{monthLabel}</h2>
        <div className="flex gap-2">
          {Object.values(STYLE).map(s => <span key={s.label} className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-semibold ${s.chip}`}><Icon name={s.icon} size={12} />{s.label}</span>)}
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={refresh} />}

      {loading ? <Loading label="Loading calendar…" /> : (
        <>
          {emptyMonth && !error && <p role="status" className="text-body-md text-ink-2 mb-3">No meetings or deadlines in {monthLabel}.</p>}
          <div className="bento overflow-x-auto">
            <div className="grid grid-cols-7 min-w-[720px]">
              {WEEKDAYS.map(d => <p key={d} className="eyebrow text-ink-3 px-2 py-2.5 text-center">{d}</p>)}
              {days.map(date => {
                const key = toDayKey(date)
                const inMonth = date.getMonth() === month.getMonth()
                return (
                  <div key={key} data-day={key} className={`min-h-28 min-w-0 border-t border-l border-surface-container p-1.5 ${inMonth ? '' : 'bg-surface-container-low/60'}`}>
                    <p className={`text-label-md mb-1 w-6 h-6 rounded-full flex items-center justify-center ${key === today ? 'bg-coral text-white' : inMonth ? 'text-ink' : 'text-ink-3'}`}>{date.getDate()}</p>
                    <ul className="flex flex-col gap-1">
                      {(byDay.get(key) || []).map(e => (
                        <li key={`${e.kind}-${e.key}`}>
                          <Link to={`/meeting/${e.meetingId}`} title={e.detail} aria-label={`${STYLE[e.kind].label}: ${e.detail}`}
                                className={`block truncate rounded-lg px-1.5 py-1 text-[11px] font-semibold hover:opacity-80 ${STYLE[e.kind].chip} ${e.done ? 'line-through opacity-60' : ''}`}>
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
