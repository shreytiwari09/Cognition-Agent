import { useEffect, useMemo, useState } from 'react'
import { getRunTrace } from '../../api'
import { Chip, Icon, Segmented, Spinner } from '../ui'
import { Markdown } from '../Minutes'
import { parseSections } from '../../lib/minutes'
import { detailMessage } from '../../lib/errors'
import {
  NODE_META, NODE_ORDER, RUN_STATUS_META, argChips, displayStatus, formatMs, isActive, runStartedAt, toolLabel,
} from '../../lib/agentRun'
import type { DisplayStatus, NodeKey, RunView, ToolCallView } from '../../lib/agentRun'
import type { RunError, RunInfo, RunStatus, TraceSpan } from '../../types'

type PanelTab = 'steps' | 'trace'

const STATUS_ICON: Record<DisplayStatus, { icon: string; className: string; label: string }> = {
  pending: { icon: 'radio_button_unchecked', className: 'text-ink-3', label: 'Not started' },
  running: { icon: 'progress_activity', className: 'text-coral anim-spin', label: 'Running' },
  waiting: { icon: 'hourglass_top', className: 'text-pending anim-pulse', label: 'Waiting for you' },
  done:    { icon: 'check_circle', className: 'text-done', label: 'Done' },
  error:   { icon: 'error', className: 'text-overdue', label: 'Failed' },
}

function StateIcon({ status }: { status: DisplayStatus }) {
  const m = STATUS_ICON[status]
  return (
    <span className="shrink-0 flex items-center">
      <Icon name={m.icon} size={22} fill={status === 'done' || status === 'error'} className={m.className} />
      <span className="sr-only">{m.label}</span>
    </span>
  )
}

// The current time, refreshed once a second while the run is active
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [active])
  return now
}

function Json({ value }: { value: unknown }) {
  return <pre className="font-mono text-[12px] leading-snug text-ink-2 bg-white rounded-xl px-3 py-2 overflow-x-auto whitespace-pre-wrap break-words">{JSON.stringify(value, null, 2)}</pre>
}

function ToolRow({ call }: { call: ToolCallView }) {
  const [open, setOpen] = useState(false)
  const label = toolLabel(call.tool)
  const chips = argChips(call.args)
  const state: DisplayStatus = call.status === 'running' ? 'running' : call.status === 'ok' ? 'done' : 'error'
  return (
    <li className="tile px-3.5 py-2.5">
      <div className="flex items-start gap-2.5">
        <Icon name="build" size={16} className="text-ink-3 mt-0.5 shrink-0" />
        <div className="min-w-0 flex-1">
          <p className="text-label-md text-ink">{label}</p>
          {chips.length > 0 && (
            <div className="flex flex-wrap gap-1.5 mt-1.5">{chips.map(c => <Chip key={c} tone="outline" className="font-medium max-w-full truncate">{c}</Chip>)}</div>
          )}
          {call.summary && <p className="text-body-sm text-ink-2 mt-1.5">{call.summary}</p>}
        </div>
        <StateIcon status={state} />
        <button type="button" onClick={() => setOpen(o => !o)} aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} raw details for ${label}`} className="btn btn-ghost btn-sm !px-1.5">
          <Icon name={open ? 'expand_less' : 'expand_more'} size={18} />
        </button>
      </div>
      {open && (
        <div className="mt-2.5 flex flex-col gap-2">
          <div><p className="eyebrow text-ink-3 mb-1">Tool</p><p className="font-mono text-[12px] text-ink-2">{call.tool}</p></div>
          <div><p className="eyebrow text-ink-3 mb-1">Arguments</p><Json value={call.args} /></div>
          <div><p className="eyebrow text-ink-3 mb-1">Result</p><Json value={{ ok: call.status === 'ok', summary: call.summary ?? null }} /></div>
        </div>
      )}
    </li>
  )
}

function NodeRow({ nodeKey, view, runStatus, isLast }: { nodeKey: NodeKey; view: RunView; runStatus: RunStatus; isLast: boolean }) {
  const [open, setOpen] = useState(false)
  const meta = NODE_META[nodeKey]
  const node = view.nodes[nodeKey]
  const status = displayStatus(nodeKey, node, runStatus, view)
  const tools = nodeKey === 'planner' ? view.tools : []
  const raw = view.events.filter(e => (e.type === 'node' && (e.node === nodeKey || (nodeKey === 'planner' && e.node === 'tools'))))
  const text = node.summary || (status === 'running' || status === 'waiting' ? meta.hint : '')
  const duration = formatMs(node.durationMs ?? view.usage?.latency_ms_by_node?.[nodeKey])
  return (
    <li className="flex gap-3.5">
      <div className="flex flex-col items-center">
        <StateIcon status={status} />
        {!isLast && <span className="w-px flex-1 bg-surface-container-high my-1" />}
      </div>
      <div className={`min-w-0 flex-1 ${isLast ? '' : 'pb-4'} ${status === 'pending' ? 'opacity-55' : ''}`}>
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <p className="text-label-lg text-ink flex items-center gap-1.5"><Icon name={meta.icon} size={16} className="text-ink-3" />{meta.label}</p>
            {text && <p className="text-body-sm text-ink-2 mt-0.5">{text}</p>}
          </div>
          {duration && <span className="text-label-md text-ink-3 shrink-0 mt-0.5">{duration}</span>}
          {raw.length > 0 && (
            <button type="button" onClick={() => setOpen(o => !o)} aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} raw events for ${meta.label}`} className="btn btn-ghost btn-sm !px-1.5 -mt-1">
              <Icon name={open ? 'expand_less' : 'expand_more'} size={18} />
            </button>
          )}
        </div>
        {open && <div className="mt-2"><Json value={raw} /></div>}
        {tools.length > 0 && (
          <ul className="flex flex-col gap-2 mt-3 ml-1" aria-label="Tool calls">
            {tools.map(t => <ToolRow key={t.callId} call={t} />)}
          </ul>
        )}
      </div>
    </li>
  )
}

function MinutesPreview({ text, streaming }: { text: string; streaming: boolean }) {
  const sections = parseSections(text)
  return (
    <div className="tile p-5">
      <p className="eyebrow text-coral-deep mb-3 flex items-center gap-1.5"><Icon name="edit_note" size={16} />Minutes of Meeting{streaming ? ' · writing…' : ''}</p>
      <div className="flex flex-col gap-4">
        {sections.map((s, i) => (
          <div key={`${s.title}-${i}`}>
            {(sections.length > 1 || text.includes('## ')) && <p className="eyebrow text-ink-2 mb-2">{s.title}</p>}
            <ul className="flex flex-col gap-2"><Markdown lines={s.lines} /></ul>
          </div>
        ))}
      </div>
      {streaming && <span className="inline-block w-0.5 h-4 bg-coral align-middle anim-pulse mt-1" aria-hidden="true" />}
    </div>
  )
}

// ─── Trace ───────────────────────────────────────────────────────────────────

const SPAN_COLOR: Record<TraceSpan['kind'], string> = { run: 'bg-ink', node: 'bg-panel', llm: 'bg-coral', tool: 'bg-forest', http: 'bg-ink-3' }
const SPAN_LABEL: Record<TraceSpan['kind'], string> = { run: 'Run', node: 'Node', llm: 'LLM call', tool: 'Tool', http: 'HTTP' }

// The backend names spans `agent.run`, `agent.node.extract`, `agent.tool.search_roster`, `gen_ai.chat gemini-...`
function spanTitle(span: TraceSpan): string {
  if (span.kind === 'run') return 'Agent run'
  if (span.name.startsWith('agent.node.')) return span.name.slice('agent.node.'.length)
  if (span.name.startsWith('agent.tool.')) return span.name.slice('agent.tool.'.length)
  return span.name
}

// `start` may be an ISO string or epoch seconds / milliseconds
function spanStartMs(start: string | number): number {
  if (typeof start === 'number') return start < 1e11 ? start * 1000 : start
  const t = Date.parse(start)
  return Number.isNaN(t) ? 0 : t
}

function attr(span: TraceSpan, ...keys: string[]): string {
  for (const k of keys) {
    const v = span.attributes?.[k]
    if (v !== undefined && v !== null && v !== '') return String(v)
  }
  return ''
}

function tokens(span: TraceSpan): string {
  const inp = attr(span, 'gen_ai.usage.input_tokens')
  const out = attr(span, 'gen_ai.usage.output_tokens')
  return inp || out ? `${inp || 0} / ${out || 0}` : ''
}

function TraceTab({ meetingId }: { meetingId: string }) {
  const [spans, setSpans] = useState<TraceSpan[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let cancelled = false
    getRunTrace(meetingId)
      .then(res => { if (!cancelled) { setSpans(res.data.spans ?? []); setError(null) } })
      .catch(err => { if (!cancelled) setError(detailMessage(err, 'Could not load the trace')) })
    return () => { cancelled = true }
  }, [meetingId, attempt])

  const layout = useMemo(() => {
    if (!spans || spans.length === 0) return null
    const starts = spans.map(s => spanStartMs(s.start))
    const origin = Math.min(...starts)
    const end = Math.max(...spans.map((s, i) => starts[i] + s.duration_ms))
    const total = Math.max(end - origin, 1)
    return spans.map((s, i) => ({ span: s, left: ((starts[i] - origin) / total) * 100, width: Math.max((s.duration_ms / total) * 100, 0.8) }))
  }, [spans])

  if (error) {
    return (
      <div className="rounded-tile bg-overdue-bg px-4 py-3 flex items-center justify-between gap-3">
        <p className="text-body-sm text-ink flex items-center gap-2"><Icon name="error" size={18} className="text-overdue" />{error}</p>
        <button className="btn btn-secondary btn-sm" onClick={() => { setError(null); setSpans(null); setAttempt(a => a + 1) }}>Try again</button>
      </div>
    )
  }
  if (!spans) return <div className="flex items-center gap-3 py-6 text-body-md text-ink-2"><Spinner size={20} />Loading the trace…</div>
  if (!layout) return <p className="text-body-md text-ink-3 py-4">No trace was recorded for this run.</p>

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center gap-3 text-label-md text-ink-2">
        {(Object.keys(SPAN_COLOR) as TraceSpan['kind'][]).map(k => (
          <span key={k} className="inline-flex items-center gap-1.5"><span className={`w-2.5 h-2.5 rounded-full ${SPAN_COLOR[k]}`} />{SPAN_LABEL[k]}</span>
        ))}
        <span className="inline-flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full bg-overdue" />Error</span>
      </div>
      <ol className="flex flex-col gap-1.5" aria-label="Trace waterfall">
        {layout.map(({ span, left, width }, i) => (
          <li key={span.span_id ?? `${span.name}-${i}`} className="grid grid-cols-[minmax(90px,1fr)_3fr] sm:grid-cols-[minmax(140px,1fr)_3fr] gap-3 items-center">
            <span className="text-body-sm text-ink truncate" title={span.name}>{spanTitle(span)}</span>
            <div className="relative h-4 rounded-full bg-surface-container-low"
                 role="img" aria-label={`${spanTitle(span)}, ${SPAN_LABEL[span.kind]}, ${formatMs(span.duration_ms)}${span.status === 'error' ? `, failed${attr(span, 'error.type') ? ` (${attr(span, 'error.type')})` : ''}` : ''}`}>
              <div className={`absolute top-0 h-4 rounded-full ${span.status === 'error' ? 'bg-overdue' : SPAN_COLOR[span.kind]}`}
                   style={{ left: `${left}%`, width: `${Math.min(width, 100 - left)}%` }} title={formatMs(span.duration_ms)} />
            </div>
          </li>
        ))}
      </ol>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-body-sm">
          <caption className="sr-only">Span details</caption>
          <thead>
            <tr className="eyebrow text-ink-3">
              <th scope="col" className="py-2 pr-4 font-bold">Span</th>
              <th scope="col" className="py-2 pr-4 font-bold">Duration</th>
              <th scope="col" className="py-2 pr-4 font-bold">Model</th>
              <th scope="col" className="py-2 pr-4 font-bold">Tokens in / out</th>
              <th scope="col" className="py-2 pr-4 font-bold">Key</th>
              <th scope="col" className="py-2 font-bold">Tool</th>
            </tr>
          </thead>
          <tbody>
            {spans.map((s, i) => (
              <tr key={s.span_id ?? `${s.name}-${i}`} className="border-t border-surface-container">
                <td className="py-2 pr-4 text-ink">{spanTitle(s)}{s.status === 'error' && <Chip tone="overdue" className="ml-2">{attr(s, 'error.type') || 'error'}</Chip>}</td>
                <td className="py-2 pr-4 text-ink-2">{formatMs(s.duration_ms)}</td>
                <td className="py-2 pr-4 text-ink-2">{attr(s, 'gen_ai.request.model') || '—'}</td>
                <td className="py-2 pr-4 text-ink-2">{tokens(s) || '—'}</td>
                <td className="py-2 pr-4 text-ink-2">{attr(s, 'cognition.key_index') || '—'}</td>
                <td className="py-2 text-ink-2">{attr(s, 'gen_ai.tool.name') || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// ─── Panel ───────────────────────────────────────────────────────────────────

function errorHeadline(error: RunError): string {
  if (error.code === 'quota') return 'All Gemini keys hit their limit — retry in a minute'
  return 'The agent run failed'
}

export default function AgentRunPanel({ meetingId, status, run, view, busy = false, streamError = null, onStop, onRetry, onReconnect, defaultTab = 'steps' }: {
  meetingId: string
  status: RunStatus
  run: RunInfo | null
  view: RunView
  busy?: boolean
  // The live connection was lost after several retries
  streamError?: string | null
  onStop?: () => void
  onRetry?: () => void
  onReconnect?: () => void
  defaultTab?: PanelTab
}) {
  const [tab, setTab] = useState<PanelTab>(defaultTab)
  const active = isActive(status)
  const now = useNow(active)
  const meta = RUN_STATUS_META[status] ?? { label: status, tone: 'info' as const }

  const started = runStartedAt(run, view)
  const finished = run?.finished_at ? Date.parse(run.finished_at) : undefined
  const elapsedMs = started !== undefined ? Math.max(0, (active ? now : finished ?? now) - started) : undefined

  const usage = view.usage ?? run?.usage ?? null
  const nodeTotal = usage ? Object.values(usage.latency_ms_by_node ?? {}).reduce((a, b) => a + b, 0) : 0
  const totalMs = nodeTotal || elapsedMs

  const error = view.error ?? run?.error ?? null
  const showError = (status === 'failed' || status === 'cancelled') && error && !(status === 'cancelled' && error.code === 'cancelled')
  // A failed run the server gave no error for
  const failedUnknown = status === 'failed' && !error
  // The guard step raises the length warning too, but it is not a prompt-injection finding
  const isTooLong = (w: string) => w.startsWith('Transcript too long:')
  const guardWarnings = [...new Set([...(run?.injection_warnings ?? []), ...view.injectionWarnings])]
  const injection = guardWarnings.filter(w => !isTooLong(w))
  const tooLong = [...new Set([...guardWarnings, ...view.warnings])].filter(isTooLong)
  const notes = [...new Set(view.warnings)].filter(w => !injection.includes(w) && !isTooLong(w))

  return (
    <section className="bento p-6" aria-label="Agent run">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-full bg-coral-wash text-coral flex items-center justify-center"><Icon name="smart_toy" /></div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-headline-sm text-ink">Agent run</p>
              <Chip tone={meta.tone} dot pulse={meta.pulse}>{meta.label}</Chip>
            </div>
            <p className="text-body-sm text-ink-2 flex items-center gap-1">
              <Icon name="timer" size={14} />
              {elapsedMs !== undefined ? <span aria-label="Elapsed time">{formatMs(elapsedMs)}</span> : 'Starting…'}
              {run?.run_number ? <span className="text-ink-3"> · run {run.run_number}</span> : null}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {active && onStop && (
            <button type="button" onClick={onStop} disabled={busy} className="btn btn-danger btn-sm" aria-label="Stop the agent run">
              <Icon name="stop_circle" size={16} />{busy ? 'Stopping…' : 'Stop'}
            </button>
          )}
          {(status === 'failed' || status === 'cancelled') && onRetry && (
            <button type="button" onClick={onRetry} disabled={busy} className="btn btn-primary btn-sm">
              <Icon name="refresh" size={16} className={busy ? 'anim-spin' : ''} />Retry
            </button>
          )}
        </div>
      </div>

      {showError && (
        <div role="alert" className="mt-5 rounded-tile bg-overdue-bg px-4 py-3 flex gap-2.5">
          <Icon name="error" size={20} className="text-overdue shrink-0 mt-px" fill />
          <div className="min-w-0">
            <p className="text-label-lg text-ink">{errorHeadline(error)}</p>
            <p className="text-body-sm text-ink-2 mt-0.5">{error.message}</p>
            {status === 'failed' && error.retryable === false && <p className="text-body-sm text-ink-2 mt-1">Retrying may not help: check the transcript or ask for support.</p>}
          </div>
        </div>
      )}

      {failedUnknown && (
        <div role="alert" className="mt-5 rounded-tile bg-overdue-bg px-4 py-3 flex gap-2.5">
          <Icon name="error" size={20} className="text-overdue shrink-0 mt-px" fill />
          <p className="text-label-lg text-ink">The agent stopped unexpectedly — see Agent logs, or retry</p>
        </div>
      )}

      {status === 'cancelled' && !showError && (
        <p className="mt-5 rounded-tile bg-surface-container-low px-4 py-3 text-body-sm text-ink-2 flex items-center gap-2"><Icon name="block" size={18} />The run was stopped. Retry to continue from where it left off.</p>
      )}

      {streamError && (
        <div role="alert" className="mt-5 rounded-tile bg-pending-bg px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <p className="text-body-sm text-ink flex items-center gap-2"><Icon name="wifi_off" size={18} className="text-pending" />Lost the live connection: {streamError}</p>
          {onReconnect && <button type="button" className="btn btn-secondary btn-sm" onClick={onReconnect}>Reconnect</button>}
        </div>
      )}

      {tooLong.length > 0 && (
        <div role="alert" className="mt-5 rounded-tile bg-pending-bg px-4 py-3 flex gap-2.5">
          <Icon name="content_cut" size={20} className="text-pending shrink-0 mt-px" />
          <div className="min-w-0">
            <p className="text-label-lg text-ink">Part of the transcript was not read</p>
            <ul className="mt-1 flex flex-col gap-0.5">{tooLong.map(w => <li key={w} className="text-body-sm text-ink-2">{w}</li>)}</ul>
          </div>
        </div>
      )}

      {injection.length > 0 && (
        <div role="alert" className="mt-5 rounded-tile bg-pending-bg px-4 py-3 flex gap-2.5">
          <Icon name="warning" size={20} className="text-pending shrink-0 mt-px" fill />
          <div className="min-w-0">
            <p className="text-label-lg text-ink">Possible prompt injection detected in the transcript — the agent treated it as data</p>
            <ul className="mt-1 flex flex-col gap-0.5">{injection.map(w => <li key={w} className="text-body-sm text-ink-2">{w}</li>)}</ul>
          </div>
        </div>
      )}

      {notes.length > 0 && (
        <div className="mt-5 rounded-tile bg-surface-container-low px-4 py-3 flex gap-2.5">
          <Icon name="info" size={20} className="text-ink-2 shrink-0 mt-px" />
          <div className="min-w-0">
            <p className="text-label-lg text-ink">The agent noted</p>
            <ul className="mt-1 flex flex-col gap-0.5">{notes.map(w => <li key={w} className="text-body-sm text-ink-2">{w}</li>)}</ul>
          </div>
        </div>
      )}

      <div className="mt-5">
        <Segmented<PanelTab> value={tab} onChange={setTab} options={[{ value: 'steps', label: 'Steps' }, { value: 'trace', label: 'Trace' }]} />
      </div>

      <div className="mt-5">
        {tab === 'steps' ? (
          <div className="flex flex-col gap-5">
            <ol className="flex flex-col" aria-label="Agent steps">
              {NODE_ORDER.map((k, i) => <NodeRow key={k} nodeKey={k} view={view} runStatus={status} isLast={i === NODE_ORDER.length - 1} />)}
            </ol>
            {view.minutes && <MinutesPreview text={view.minutes} streaming={active && view.nodes.summarize.status === 'running'} />}
          </div>
        ) : (
          <TraceTab meetingId={meetingId} />
        )}
      </div>

      {usage && usage.llm_calls !== undefined && (   // the backend sends {} until the first model call has finished
        <div className="mt-5 pt-4 border-t border-surface-container flex flex-wrap items-center gap-x-4 gap-y-1 text-label-md text-ink-2">
          <span>{usage.llm_calls} LLM call{usage.llm_calls === 1 ? '' : 's'}</span>
          <span aria-hidden="true">·</span>
          <span>{(usage.input_tokens ?? 0).toLocaleString()} in / {(usage.output_tokens ?? 0).toLocaleString()} out tokens</span>
          <span aria-hidden="true">·</span>
          <span>{usage.tool_calls ?? 0} tool call{usage.tool_calls === 1 ? '' : 's'}</span>
          {totalMs !== undefined && <><span aria-hidden="true">·</span><span>{formatMs(totalMs)} total</span></>}
        </div>
      )}
    </section>
  )
}
