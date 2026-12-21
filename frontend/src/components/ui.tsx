import type { CSSProperties, ReactNode } from 'react'
import { avatarColor, initials } from '../lib/format'
import type { Tone } from '../types'

const TONES: Record<Tone, string> = {
  done:      'bg-done-bg text-done',
  pending:   'bg-pending-bg text-pending',
  overdue:   'bg-overdue-bg text-overdue',
  escalated: 'bg-escalated-bg text-escalated',
  info:      'bg-info-bg text-info',
  coral:     'bg-coral-soft text-coral-deep',
  dark:      'bg-panel text-white',
  outline:   'bg-white text-ink-2 border border-inset',
}
const DOTS: Record<Tone, string> = {
  done: 'bg-done', pending: 'bg-pending', overdue: 'bg-overdue', escalated: 'bg-escalated',
  info: 'bg-ink-3', coral: 'bg-coral', dark: 'bg-white', outline: 'bg-ink-3',
}

export function Icon({ name, className = '', fill = false, size }: { name: string; className?: string; fill?: boolean; size?: number }) {
  return (
    <span className={`icon ${fill ? 'icon-fill' : ''} ${className}`} style={size ? { fontSize: size } : undefined} aria-hidden="true">
      {name}
    </span>
  )
}

export function Logo({ dark = false, compact = false }: { dark?: boolean; compact?: boolean }) {
  return (
    <div className="flex items-center gap-2.5">
      <div className="w-8 h-8 rounded-lg bg-coral flex items-center justify-center shrink-0">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z" fill="white" stroke="white" strokeWidth="1.2" strokeLinejoin="round" />
        </svg>
      </div>
      {!compact && (
        <div className="flex flex-col leading-none">
          <span className={`text-[16px] font-semibold tracking-tight ${dark ? 'text-white' : 'text-ink'}`}>Cognition</span>
          <span className={`text-[11px] font-medium mt-0.5 ${dark ? 'text-ink-3' : 'text-ink-2'}`}>MeetingOS</span>
        </div>
      )}
    </div>
  )
}

export function Avatar({ name, size = 32, ring = false }: { name: string; size?: number; ring?: boolean }) {
  return (
    <div
      className={`rounded-full flex items-center justify-center text-white font-bold shrink-0 ${ring ? 'ring-2 ring-white' : ''}`}
      style={{ width: size, height: size, background: avatarColor(name), fontSize: Math.max(10, size * 0.36) }}
      title={name}
    >
      {initials(name)}
    </div>
  )
}

export function AvatarStack({ names = [], max = 4, size = 28 }: { names?: string[]; max?: number; size?: number }) {
  const shown = names.slice(0, max)
  return (
    <div className="flex items-center">
      {shown.map((n, i) => <div key={n + i} className={i ? '-ml-2' : ''}><Avatar name={n} size={size} ring /></div>)}
      {names.length > max && (
        <div className="-ml-2 rounded-full bg-surface-container-high text-ink-2 font-semibold ring-2 ring-white flex items-center justify-center"
             style={{ width: size, height: size, fontSize: size * 0.36 }}>+{names.length - max}</div>
      )}
    </div>
  )
}

export function Chip({ tone = 'info', dot = false, pulse = false, children, className = '' }: {
  tone?: Tone; dot?: boolean; pulse?: boolean; children?: ReactNode; className?: string
}) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[12px] leading-none font-semibold whitespace-nowrap ${TONES[tone] || TONES.info} ${className}`}>
      {dot && <span className={`w-1.5 h-1.5 rounded-full ${DOTS[tone] || DOTS.info} ${pulse ? 'anim-pulse' : ''}`} />}
      {children}
    </span>
  )
}

export function Spinner({ size = 28 }: { size?: number }) {
  return (
    <div className="anim-spin rounded-full border-[3px] border-coral-soft border-t-coral" style={{ width: size, height: size }} />
  )
}

export function Loading({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-24 text-ink-2 text-body-md">
      <Spinner />{label}
    </div>
  )
}

export function EmptyState({ icon = 'inbox', title, text, action }: {
  icon?: string; title: string; text?: string; action?: ReactNode
}) {
  return (
    <div className="bento flex flex-col items-center text-center px-6 py-14">
      <div className="w-14 h-14 rounded-2xl bg-coral-wash text-coral flex items-center justify-center mb-4">
        <Icon name={icon} size={28} />
      </div>
      <p className="text-headline-sm text-ink">{title}</p>
      {text && <p className="text-body-md text-ink-2 mt-1 max-w-md">{text}</p>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  )
}

type BarTone = 'coral' | 'done' | 'pending' | 'overdue' | 'dark' | 'info'

export function ProgressBar({ value = 0, tone = 'coral', height = 6, track = 'bg-subtle' }: {
  value?: number; tone?: BarTone; height?: number; track?: string
}) {
  const fill = { coral: 'bg-coral', done: 'bg-done', pending: 'bg-[#f59e0b]', overdue: 'bg-overdue', dark: 'bg-panel', info: 'bg-ink-3' }[tone]
  return (
    <div className={`w-full rounded-full overflow-hidden ${track}`} style={{ height }}>
      <div className={`h-full rounded-full ${fill} transition-[width] duration-500`} style={{ width: `${Math.max(0, Math.min(100, value * 100))}%` }} />
    </div>
  )
}

export function Segmented<T extends string>({ options, value, onChange, className = '' }: {
  options: { value: T; label: string; count?: number }[]
  value: T
  onChange: (value: T) => void
  className?: string
}) {
  return (
    <div className={`segmented ${className}`}>
      {options.map(o => (
        <button key={o.value} type="button" data-active={value === o.value} onClick={() => onChange(o.value)}>
          {o.label}{o.count !== undefined && <span className="ml-1.5 text-ink-3">{o.count}</span>}
        </button>
      ))}
    </div>
  )
}

export function StatCard({ title, value, unit, sub, tone, children, hero = false }: {
  title: string; icon?: string; value: ReactNode; unit?: string; sub?: ReactNode
  tone?: Tone; children?: ReactNode; hero?: boolean
}) {
  // One layout for every figure: label on top, the figure and its note at the bottom. `hero` marks the figure that is
  // live right now (an active run) with the accent colour, and only while it is above zero.
  const live = hero && typeof value === 'number' && value > 0
  const color = live ? 'text-action-ink'
    : (tone && ({ done: 'text-done', overdue: 'text-overdue', pending: 'text-pending', coral: 'text-action-ink' } as Partial<Record<Tone, string>>)[tone]) || 'text-ink'
  return (
    <div className="bento p-4 min-h-[116px]">
      <p className="text-label-lg text-ink-2">{title}</p>
      <div className="mt-3">
        <p className={`text-[32px] leading-none font-semibold tracking-tight tabular-nums ${color}`}>{value}{unit && <span className="text-body-md font-medium text-ink-2 ml-1.5">{unit}</span>}</p>
        {sub && <p className="text-body-sm text-ink-2 mt-2">{sub}</p>}
        {children}
      </div>
    </div>
  )
}

export interface StatItem { label: string; value: ReactNode; unit?: string; sub?: ReactNode; tone?: Tone; live?: boolean; children?: ReactNode }

// One row of figures in a single panel: label, figure and a short note. The figure is coloured only when it means something.
export function StatStrip({ items, className = '' }: { items: StatItem[]; className?: string }) {
  const toneClass: Partial<Record<Tone, string>> = { done: 'text-done', overdue: 'text-overdue', pending: 'text-pending', coral: 'text-action-ink' }
  return (
    <div className={`bento grid grid-cols-2 lg:[grid-template-columns:repeat(var(--n),minmax(0,1fr))] ${className}`} style={{ '--n': items.length } as CSSProperties}>
      {items.map(it => (
        <div key={it.label} className="p-4 border-black/8 max-lg:[&:nth-child(n+3)]:border-t max-lg:even:border-l lg:border-l lg:first:border-l-0">
          <p className="text-label-md text-ink-2">{it.label}</p>
          <p className={`text-headline-md tabular-nums mt-1 ${it.live ? 'text-action-ink' : (it.tone && toneClass[it.tone]) || 'text-ink'}`}>
            {it.value}{it.unit && <span className="text-body-md font-normal text-ink-2 ml-1.5">{it.unit}</span>}
          </p>
          {it.sub && <p className="text-[12px] text-ink-2 mt-1.5 leading-snug">{it.sub}</p>}
          {it.children}
        </div>
      ))}
    </div>
  )
}

export function SectionHeader({ title, subtitle, actions }: {
  eyebrow?: ReactNode; title: string; subtitle?: string; actions?: ReactNode
}) {
  return (
    <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-4 mb-6">
      <div className="min-w-0">
        <h1 className="text-headline-lg text-ink">{title}</h1>
        {subtitle && <p className="text-body-md text-ink-2 mt-1 max-w-2xl">{subtitle}</p>}
      </div>
      {actions && <div className="flex items-center gap-2.5 flex-wrap shrink-0">{actions}</div>}
    </div>
  )
}

export function EvidenceQuote({ quote, speaker, label = 'Verbatim evidence', tone = 'coral', compact = false }: {
  quote?: string; speaker?: string; label?: string; tone?: 'coral' | 'done' | 'overdue'; compact?: boolean
}) {
  if (!quote) return null
  const bar = tone === 'done' ? 'border-done' : tone === 'overdue' ? 'border-overdue' : 'border-coral'
  return (
    <div className={`rounded-tile bg-surface-container-low border-l-[3px] ${bar} ${compact ? 'px-3 py-2' : 'px-4 py-3'}`}>
      {!compact && <p className="eyebrow text-coral-deep mb-1.5 flex items-center gap-1"><Icon name="format_quote" size={14} />{label}</p>}
      <p className="text-body-sm italic text-ink leading-relaxed">“{quote}”</p>
      {speaker && <p className="text-[12px] text-ink-2 mt-1.5">— {speaker}</p>}
    </div>
  )
}
