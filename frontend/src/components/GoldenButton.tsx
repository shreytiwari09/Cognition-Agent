import type { ButtonHTMLAttributes, PointerEvent } from 'react'

// The landing page's main call-to-action. A warm light inside the button follows the pointer
// (it only sets two CSS variables; the look lives in .btn-golden in index.css).
export default function GoldenButton({ className = '', onPointerMove, onPointerLeave, children, ...rest }: ButtonHTMLAttributes<HTMLButtonElement>) {
  const move = (e: PointerEvent<HTMLButtonElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    e.currentTarget.style.setProperty('--gx', `${Math.round(((e.clientX - r.left) / r.width) * 100)}%`)
    e.currentTarget.style.setProperty('--gy', `${Math.round(((e.clientY - r.top) / r.height) * 100)}%`)
    onPointerMove?.(e)
  }
  const leave = (e: PointerEvent<HTMLButtonElement>) => {
    e.currentTarget.style.removeProperty('--gx')
    e.currentTarget.style.removeProperty('--gy')
    onPointerLeave?.(e)
  }
  return (
    <button type="button" {...rest} onPointerMove={move} onPointerLeave={leave} className={`btn btn-golden ${className}`}>
      {children}
    </button>
  )
}
