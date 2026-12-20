// A transcript as written, with each speaker's name set apart
export default function Transcript({ text }: { text: string }) {
  return (
    <div className="flex flex-col gap-2.5 max-h-[70vh] overflow-y-auto">
      {text.split('\n').filter(Boolean).map((line, i) => {
        const m = line.match(/^([^:]{1,40}):\s*(.*)$/)
        return (
          <p key={i} className="text-body-md text-ink-2 leading-relaxed">
            {m ? <><span className="font-semibold text-ink">{m[1]}</span>: {m[2]}</> : line}
          </p>
        )
      })}
    </div>
  )
}
