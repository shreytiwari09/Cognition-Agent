import { useEffect, useRef, useState } from 'react'
import { chatMeeting } from '../api'
import { Icon } from './ui'
import type { ChatTurn } from '../types'

export function ChatPanel({ meetingId, onClose, autoFocus, subtitle }: { meetingId: string; onClose?: () => void; autoFocus?: boolean; subtitle?: string }) {
  // onClose closes the panel (desktop column or mobile drawer)
  // `skip` marks what is shown but never sent back as history: the greeting, and a failed question with its error
  const [messages, setMessages] = useState<(ChatTurn & { skip?: boolean })[]>([{ role: 'ai', content: 'Ask me about this meeting: what was said, who owns what, deadlines, decisions and risks. I answer from the transcript and the saved tasks.', skip: true }])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)
  const SUGGESTIONS = ['Who is assigned what?', 'What was decided?', 'What are the open risks?']

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }) }, [messages])

  async function send(text?: string) {
    const q = (text ?? input).trim()
    if (!q || loading) return
    const history = messages.filter(m => !m.skip).slice(-6).map(({ role, content }) => ({ role, content }))
    setMessages(prev => [...prev, { role: 'user', content: q }])
    setInput('')
    setLoading(true)
    try {
      const res = await chatMeeting(meetingId, { message: q, history })
      setMessages(prev => [...prev, { role: 'ai', content: res.data.response }])
    } catch {
      setMessages(prev => [...prev.slice(0, -1), { ...prev[prev.length - 1], skip: true }, { role: 'ai', content: 'Sorry, I could not answer that. Please try again.', skip: true }])
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="bento p-5 flex flex-col max-h-160">
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2.5">
          <div className="w-9 h-9 rounded-full bg-coral text-white flex items-center justify-center"><Icon name="auto_awesome" size={18} /></div>
          <div>
            <p className="text-label-lg text-ink">Ask your meeting</p>
            <p className="text-[11px] text-ink-2 truncate max-w-64">{subtitle ?? 'Transcript, tasks, decisions and risks'}</p>
          </div>
        </div>
        {onClose && <button onClick={onClose} className="btn btn-ghost btn-sm" aria-label="Close"><Icon name="close" size={18} /></button>}
      </div>
      <div className="flex-1 overflow-y-auto no-scrollbar flex flex-col gap-3 py-2 min-h-40">
        {messages.map((m, i) => (
          <div key={i} className={`max-w-[88%] px-4 py-2.5 text-body-sm leading-relaxed ${
            m.role === 'user' ? 'self-end bg-coral text-white rounded-2xl rounded-br-md' : 'self-start bg-surface-container-low text-ink rounded-2xl rounded-bl-md'}`}>
            {m.content}
          </div>
        ))}
        {loading && <div className="self-start bg-surface-container-low rounded-2xl px-4 py-3 flex gap-1">{[0, 1, 2].map(i => <span key={i} className="w-1.5 h-1.5 rounded-full bg-ink-3 anim-pulse" style={{ animationDelay: `${i * 0.2}s` }} />)}</div>}
        <div ref={endRef} />
      </div>
      {messages.length === 1 && (
        <div className="flex flex-wrap gap-1.5 mb-3">
          {SUGGESTIONS.map(s => <button key={s} onClick={() => send(s)} className="rounded-full bg-surface-container-low hover:bg-surface-container px-3 py-1.5 text-[12px] text-ink-2">{s}</button>)}
        </div>
      )}
      <form onSubmit={e => { e.preventDefault(); send() }} className="relative">
        <input autoFocus={autoFocus} className="field pr-12" value={input} onChange={e => setInput(e.target.value)} placeholder="Ask anything about this meeting…" />
        <button type="submit" disabled={!input.trim() || loading} className="absolute right-1.5 top-1/2 -translate-y-1/2 w-8 h-8 rounded-full bg-coral text-white flex items-center justify-center disabled:opacity-40">
          <Icon name="arrow_upward" size={18} />
        </button>
      </form>
    </div>
  )
}
