import { createContext, createElement, useContext, useEffect, useState } from 'react'
import type { ReactNode } from 'react'

interface PageMeta {
  crumb: string | null
  setCrumb: (crumb: string | null) => void
}

// Lets a page give the shell a better breadcrumb (e.g. a meeting's title) and sets the browser tab title
const PageMetaContext = createContext<PageMeta>({ crumb: null, setCrumb: () => {} })

export function PageMetaProvider({ children }: { children: ReactNode }) {
  const [crumb, setCrumb] = useState<string | null>(null)
  return createElement(PageMetaContext.Provider, { value: { crumb, setCrumb } }, children)
}

export function usePageMeta(): PageMeta {
  return useContext(PageMetaContext)
}

export function useDocumentTitle(title?: string | null) {
  useEffect(() => {
    if (!title) return
    const previous = document.title
    document.title = `${title} · MeetingOS`
    return () => { document.title = previous }
  }, [title])
}
