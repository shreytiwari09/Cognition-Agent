// Renders the agent's minutes markdown (bullets and **bold**), shared by the Summary tab and the live preview
function Inline({ text }: { text: string }) {
  // **bold** support for agent-written markdown
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith('**') && part.endsWith('**') ? <strong key={i} className="font-semibold text-ink">{part.slice(2, -2)}</strong> : part)
}

export function Markdown({ lines }: { lines: string[] }) {
  return lines.map((raw, i) => {
    const line = raw.trim()
    if (!line) return null
    const bullet = line.match(/^[-*•]\s+(.*)/)
    if (bullet) return <li key={i} className="flex gap-2.5 text-body-md text-ink-2"><span className="w-1.5 h-1.5 rounded-full bg-coral mt-2 shrink-0" /><span><Inline text={bullet[1]} /></span></li>
    return <p key={i} className="text-body-md text-ink-2 leading-relaxed"><Inline text={line} /></p>
  })
}
