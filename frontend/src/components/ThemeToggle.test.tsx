import { afterEach, describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import ThemeToggle from './ThemeToggle'
import { setTheme } from '../hooks/useTheme'

afterEach(() => { delete document.documentElement.dataset.theme; localStorage.clear() })

describe('ThemeToggle', () => {
  it('switches the page to dark and back, and remembers the choice', () => {
    setTheme('light')
    render(<ThemeToggle />)
    fireEvent.click(screen.getByRole('button', { name: 'Switch to dark mode' }))
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(localStorage.getItem('meetingos_theme')).toBe('dark')
    fireEvent.click(screen.getByRole('button', { name: 'Switch to light mode' }))
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(localStorage.getItem('meetingos_theme')).toBe('light')
  })
})
