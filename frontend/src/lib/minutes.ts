// Splits agent-written Minutes of Meeting markdown ("## Heading" sections) for display
export interface Section { title: string; lines: string[] }

export function parseSections(mom?: string): Section[] {
  const sections: Section[] = []
  let current: Section | null = null
  for (const line of (mom || '').split('\n')) {
    const h = line.match(/^##\s+(.+)/)
    if (h) { current = { title: h[1].trim(), lines: [] }; sections.push(current) }
    else if (current) current.lines.push(line)
  }
  return sections.length ? sections : [{ title: 'Meeting summary', lines: (mom || '').split('\n') }]
}
