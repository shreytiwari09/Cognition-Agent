import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import KnowledgePage from './KnowledgePage'
import { ToastProvider } from '../contexts/ToastContext'
import type { KnowledgeItem, Lesson, Role } from '../types'

const api = vi.hoisted(() => ({
  listKnowledge: vi.fn(), listLessons: vi.fn(), bulkKnowledge: vi.fn(), createKnowledge: vi.fn(),
  updateKnowledge: vi.fn(), deleteKnowledge: vi.fn(), deleteLesson: vi.fn(),
}))
vi.mock('../api', () => api)

const auth = vi.hoisted(() => ({ role: 'pm' as Role }))
vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ userProfile: { uid: 'u1', name: 'Olivia', email: '', role: auth.role, companyId: 'c1' } }),
}))

const bms: KnowledgeItem = { key: 'bms', kind: 'acronym', term: 'BMS', aliases: ['billing system'], meaning: 'Billing Management System', source: 'manual' }
const atlas: KnowledgeItem = { key: 'atlas', kind: 'project', term: 'Atlas', aliases: [], meaning: 'Analytics warehouse', source: 'learned' }
const lesson: Lesson = { key: 'l1', text: 'Do not assign “look into it” to the speaker.', kind: 'ownership', keywords: [], source_meeting_id: 'm2', created_at: '2026-01-05T09:00:00Z' }

function setup(role: Role = 'pm', path = '/knowledge?tab=glossary') {
  auth.role = role
  render(<MemoryRouter initialEntries={[path]}><ToastProvider><KnowledgePage /></ToastProvider></MemoryRouter>)
}

beforeEach(() => {
  vi.clearAllMocks()
  api.listKnowledge.mockResolvedValue({ data: { items: [bms, atlas] } })
  api.listLessons.mockResolvedValue({ data: { items: [lesson] } })
})

describe('KnowledgePage', () => {
  it('lists the glossary with kind and source chips, and filters by search', async () => {
    setup()
    expect(await screen.findByText('Billing Management System')).toBeInTheDocument()
    expect(screen.getByText('Acronym')).toBeInTheDocument()
    expect(screen.getByText('Learned')).toBeInTheDocument()
    expect(screen.getByText(/Also called: billing system/)).toBeInTheDocument()
    await userEvent.setup().type(screen.getByLabelText('Search the glossary'), 'warehouse')
    expect(screen.queryByText('Billing Management System')).not.toBeInTheDocument()
    expect(screen.getByText('Analytics warehouse')).toBeInTheDocument()
  })

  it('shows the created count and the skipped lines after a bulk paste', async () => {
    api.bulkKnowledge.mockResolvedValue({ data: { created: 2, skipped: ['not a valid line'] } })
    setup()
    const user = userEvent.setup()
    await screen.findByText('Billing Management System')
    await user.click(screen.getByRole('button', { name: /Bulk paste/ }))
    const form = within(screen.getByRole('form', { name: 'Bulk paste' }))
    await user.type(form.getByLabelText('Terms to import'), 'PSR: Pipeline status report{Enter}Orion - mobile rewrite{Enter}not a valid line')
    await user.click(form.getByRole('button', { name: /Import terms/ }))

    expect(api.bulkKnowledge).toHaveBeenCalledWith('PSR: Pipeline status report\nOrion - mobile rewrite\nnot a valid line')
    const result = await form.findByRole('status')
    expect(result).toHaveTextContent('2 terms created, 1 line skipped')
    expect(within(result).getByText('not a valid line')).toBeInTheDocument()
    // The glossary is reloaded so the new terms show up
    await waitFor(() => expect(api.listKnowledge).toHaveBeenCalledTimes(2))
  })

  it('keeps the bulk import result when the reload afterwards fails', async () => {
    api.bulkKnowledge.mockResolvedValue({ data: { created: 1, skipped: ['bad line'] } })
    setup()
    const user = userEvent.setup()
    await screen.findByText('Billing Management System')
    await user.click(screen.getByRole('button', { name: /Bulk paste/ }))
    const form = within(screen.getByRole('form', { name: 'Bulk paste' }))
    await user.type(form.getByLabelText('Terms to import'), 'PSR: report{Enter}bad line')
    api.listKnowledge.mockRejectedValueOnce(new Error('offline'))
    await user.click(form.getByRole('button', { name: /Import terms/ }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load company knowledge.')
    expect(screen.getByRole('status')).toHaveTextContent('1 term created, 1 line skipped')
    expect(screen.getByLabelText('Terms to import')).toHaveValue('bad line')
    // Retrying brings the list back without closing the panel
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
    expect(screen.getByRole('status')).toBeInTheDocument()
  })

  it('is read-only for employees: no add, bulk paste, edit or delete', async () => {
    setup('employee')
    expect(await screen.findByText('Billing Management System')).toBeInTheDocument()
    expect(screen.getByText(/Owners and managers keep it up to date/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Add term/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Bulk paste/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Edit/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Delete/ })).not.toBeInTheDocument()

    await userEvent.setup().click(screen.getByRole('button', { name: /Learned lessons/ }))
    expect(screen.getByText(/Do not assign/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Delete lesson/ })).not.toBeInTheDocument()
  })

  it('lets writers delete a lesson and explains the empty state', async () => {
    api.deleteLesson.mockResolvedValue({ data: { ok: true } })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /Learned lessons/ }))
    await user.click(screen.getByRole('button', { name: /Delete lesson/ }))
    expect(api.deleteLesson).toHaveBeenCalledWith('l1')
    expect(await screen.findByText('No lessons yet')).toBeInTheDocument()
    expect(screen.getByText(/give a reason/)).toBeInTheDocument()
  })

  it('shows an error with a retry when loading fails', async () => {
    api.listKnowledge.mockRejectedValueOnce(new Error('offline'))
    setup()
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load company knowledge.')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Billing Management System')).toBeInTheDocument()
  })

  it('hides Add term and Bulk paste until the first load worked, and shows a pending Retry', async () => {
    api.listKnowledge.mockRejectedValueOnce(new Error('offline'))
    let finish: (value: unknown) => void = () => {}
    api.listKnowledge.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    setup()
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load company knowledge.')
    expect(screen.queryByRole('button', { name: /Add term/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Bulk paste/ })).not.toBeInTheDocument()

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
    expect(screen.getByRole('button', { name: /Retrying/ })).toBeDisabled()
    await act(async () => { finish({ data: { items: [bms] } }) })
    expect(await screen.findByText('Billing Management System')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Add term/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Bulk paste/ })).toBeInTheDocument()
  })

  it('reloads the list after a save, so a renamed term shows under its new key', async () => {
    api.updateKnowledge.mockResolvedValue({ data: { ...bms, key: 'bms2', term: 'BMS2' } })
    setup()
    const user = userEvent.setup()
    await screen.findByText('Billing Management System')
    await user.click(screen.getByRole('button', { name: 'Edit BMS' }))
    const form = within(screen.getByRole('form', { name: 'Edit term' }))
    await user.clear(form.getByPlaceholderText('e.g. BMS'))
    await user.type(form.getByPlaceholderText('e.g. BMS'), 'BMS2')
    api.listKnowledge.mockResolvedValue({ data: { items: [{ ...bms, key: 'bms2', term: 'BMS2' }, atlas] } })
    await user.click(form.getByRole('button', { name: /Save changes/ }))
    await waitFor(() => expect(api.listKnowledge).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('BMS2')).toBeInTheDocument()
    expect(screen.queryByText('BMS')).not.toBeInTheDocument()
  })

  it('refreshes the list when a delete finds the term already gone (404)', async () => {
    api.deleteKnowledge.mockRejectedValue(Object.assign(new Error('nf'), { response: { status: 404, data: { detail: 'Knowledge entry not found' } } }))
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    setup()
    await screen.findByText('Billing Management System')
    api.listKnowledge.mockResolvedValue({ data: { items: [atlas] } })
    await userEvent.setup().click(screen.getByRole('button', { name: 'Delete BMS' }))
    await waitFor(() => expect(api.listKnowledge).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.queryByText('Billing Management System')).not.toBeInTheDocument())
    expect(screen.getByText('Analytics warehouse')).toBeInTheDocument()
  })
})
