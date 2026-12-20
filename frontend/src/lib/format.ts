// Small presentation helpers shared across screens

import type { MeetingStatus, PersonStatus, Role, Severity, TaskStatus, Tone } from '../types'

interface StatusMeta { label: string; tone: Tone; pulse?: boolean }

export const ROLE_LABEL: Record<Role, string> = { pm: 'Owner', manager: 'Manager', employee: 'Employee' }

export const DEPARTMENTS = ['Engineering', 'Product', 'Design', 'Data & Analytics', 'Marketing', 'Sales',
  'Customer Success', 'Operations', 'Finance', 'People & HR', 'Legal']

export function duration(minutes?: number | null, estimated?: boolean) {
  if (!minutes) return ''
  const text = minutes >= 60 ? `${Math.floor(minutes / 60)}h ${minutes % 60 ? `${minutes % 60}m` : ''}`.trim() : `${minutes} min`
  return estimated ? `~${text}` : text
}

export const TASK_STATUS: Record<TaskStatus, StatusMeta> = {
  pending:     { label: 'Pending',     tone: 'pending' },
  in_progress: { label: 'In progress', tone: 'pending' },
  done:        { label: 'Done',        tone: 'done' },
  overdue:     { label: 'Overdue',     tone: 'overdue' },
  escalated:   { label: 'Escalated',   tone: 'escalated' },
}

export const MEETING_STATUS: Record<MeetingStatus, StatusMeta> = {
  processing:        { label: 'Processing',        tone: 'coral', pulse: true },
  awaiting_approval: { label: 'Awaiting approval', tone: 'pending' },
  executing:         { label: 'Applying actions',  tone: 'coral', pulse: true },
  completed:         { label: 'Completed',         tone: 'done' },
  failed:            { label: 'Failed',            tone: 'overdue' },
  cancelled:         { label: 'Cancelled',         tone: 'outline' },
}

export const PERSON_STATUS: Record<PersonStatus, StatusMeta> = {
  at_risk:   { label: 'At risk',         tone: 'overdue' },
  attention: { label: 'Needs attention', tone: 'pending' },
  on_track:  { label: 'On track',        tone: 'done' },
  no_tasks:  { label: 'No tasks yet',    tone: 'info' },
}

export const SEVERITY: Record<Severity, StatusMeta> = {
  critical: { label: 'Critical', tone: 'overdue' },
  warning:  { label: 'Warning',  tone: 'pending' },
  info:     { label: 'Info',     tone: 'info' },
}

export function initials(name = '') {
  return name.trim().split(/\s+/).slice(0, 2).map(p => p[0]?.toUpperCase() || '').join('') || '?'
}

const AVATAR_COLORS = ['#ff5722', '#15803d', '#1d4ed8', '#7c3aed', '#b45309', '#0e7490', '#be185d', '#4d7c0f']
export function avatarColor(name = '') {
  let h = 0
  for (const ch of name.toLowerCase()) h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return AVATAR_COLORS[h % AVATAR_COLORS.length]
}

export const titleCase = (s?: string | null) => (s || '').replace(/\b\w/g, c => c.toUpperCase())

export function pct(v?: number | null) {
  return v === null || v === undefined ? '—' : `${Math.round(v * 100)}%`
}

export type DateInput = string | number | Date

export function shortDate(d?: DateInput | null) {
  if (!d) return ''
  const date = new Date(d)
  return Number.isNaN(date.getTime()) ? String(d) : date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

export function dateTime(d?: DateInput | null) {
  if (!d) return ''
  const date = new Date(d)
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) + ', ' +
         date.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })
}

const pad = (n: number) => String(n).padStart(2, '0')
export const toDayKey = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
// A bare date, or midnight UTC, names a calendar day: take it as written instead of shifting it by time zone
const DATE_ONLY = /^(\d{4}-\d{2}-\d{2})(?:T00:00(?::00(?:\.0+)?)?(?:Z|\+00:00)?)?$/

// The calendar day of a date string as YYYY-MM-DD; '' for free text such as "next week"
export function dayKey(value?: string | null): string {
  if (!value) return ''
  const bare = DATE_ONLY.exec(value)
  if (bare) return bare[1]
  if (!/^\d{4}-\d{2}-\d{2}[T ]/.test(value)) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : toDayKey(date)
}

export const dayDate = (key: string) => new Date(`${key}T00:00:00`)

export function meetingDay(value?: string | null) {
  const key = dayKey(value)
  return key ? dayDate(key).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }) : ''
}

// Day and time, or only the day when no time of day was recorded
export function meetingWhen(value?: string | null) {
  const bare = value ? DATE_ONLY.exec(value) : null
  return bare ? shortDate(dayDate(bare[1])) : dateTime(value)
}

export function relativeDay(d?: DateInput | null) {
  if (!d) return ''
  const date = new Date(d)
  if (Number.isNaN(date.getTime())) return String(d)
  const today = new Date(); today.setHours(0, 0, 0, 0)
  const that = new Date(date); that.setHours(0, 0, 0, 0)
  const days = Math.round((that.getTime() - today.getTime()) / 86400000)
  if (days === 0) return 'Today'
  if (days === 1) return 'Tomorrow'
  if (days === -1) return 'Yesterday'
  if (days > 1 && days < 7) return `In ${days} days`
  if (days < -1 && days > -7) return `${-days} days ago`
  return shortDate(date)
}

// Days until a task deadline (negative = overdue); null when there is no usable date
export function daysUntil(deadline?: DateInput | null): number | null {
  if (!deadline) return null
  const date = new Date(deadline)
  if (Number.isNaN(date.getTime())) return null
  const today = new Date(); today.setHours(0, 0, 0, 0)
  date.setHours(0, 0, 0, 0)
  return Math.round((date.getTime() - today.getTime()) / 86400000)
}

export function greeting() {
  const h = new Date().getHours()
  return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'
}

export const rateTone = (r?: number | null): 'info' | 'done' | 'pending' | 'overdue' => (r === null || r === undefined ? 'info' : r >= 0.8 ? 'done' : r >= 0.6 ? 'pending' : 'overdue')

// Verdict for a 0-100 AI confidence score (shared by TaskCard and the approval cards)
export function confidenceMeta(c: number): { label: string; tone: 'done' | 'pending' | 'overdue' } {
  return c >= 80 ? { label: 'High', tone: 'done' } : c >= 50 ? { label: 'Moderate', tone: 'pending' } : { label: 'Low', tone: 'overdue' }
}
