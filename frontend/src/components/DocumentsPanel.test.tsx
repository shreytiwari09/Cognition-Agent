import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import DocumentsPanel from './DocumentsPanel'
import { ToastProvider } from '../contexts/ToastContext'

const api = vi.hoisted(() => ({
  listDocuments: vi.fn(), getDocument: vi.fn(), uploadDocument: vi.fn(), createTextDocument: vi.fn(), updateDocument: vi.fn(), deleteDocument: vi.fn(),
}))
vi.mock('../api', () => api)

const handbook = { id: 'd1', name: 'Handbook', source: 'text', chars: 11, chunks: 1, status: 'ready', error: null }
const scan = { id: 'd2', name: 'scan.pdf', source: 'file', chars: 0, chunks: 0, status: 'failed', error: 'No readable text.' }
const setup = () => render(<ToastProvider><DocumentsPanel /></ToastProvider>)

beforeEach(() => {
  vi.clearAllMocks()
  api.listDocuments.mockResolvedValue({ data: { items: [handbook, scan] } })
  api.getDocument.mockResolvedValue({ data: { ...handbook, text: 'BMS = billing' } })
  api.uploadDocument.mockResolvedValue({ data: handbook })
  api.createTextDocument.mockResolvedValue({ data: handbook })
  api.updateDocument.mockResolvedValue({ data: handbook })
  api.deleteDocument.mockResolvedValue({ data: { ok: true } })
})

describe('DocumentsPanel', () => {
  it('lists documents with their status, and opens, edits and deletes one', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    setup()
    const user = userEvent.setup()
    expect(await screen.findByText('Ready for the agent')).toBeInTheDocument()
    expect(screen.getByText('No readable text.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Open Handbook' }))
    expect(await screen.findByText('BMS = billing')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Edit Handbook' }))
    const form = within(await screen.findByRole('form', { name: 'Edit document' }))
    await user.clear(form.getByLabelText('Name'))
    await user.type(form.getByLabelText('Name'), 'Handbook v2')
    await user.click(form.getByRole('button', { name: /Save document/ }))
    expect(api.updateDocument).toHaveBeenCalledWith('d1', { name: 'Handbook v2', text: 'BMS = billing' })

    await user.click(screen.getByRole('button', { name: 'Delete scan.pdf' }))
    expect(api.deleteDocument).toHaveBeenCalledWith('d2')
    await waitFor(() => expect(api.listDocuments).toHaveBeenCalledTimes(3))
  })

  it('adds pasted text and uploaded files, and refuses a wrong type or an oversized file', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /Paste text/ }))
    const form = within(screen.getByRole('form', { name: 'Paste text' }))
    await user.click(form.getByRole('button', { name: /Save document/ }))
    expect(form.getByRole('alert')).toHaveTextContent('A name and some text are both needed.')
    await user.type(form.getByLabelText('Name'), 'Notes')
    await user.type(form.getByLabelText(/^Text/), 'Orion ships in May')
    await user.click(form.getByRole('button', { name: /Save document/ }))
    expect(api.createTextDocument).toHaveBeenCalledWith('Notes', 'Orion ships in May')

    const input = screen.getByLabelText('Upload file')
    fireEvent.change(input, { target: { files: [new File(['x'], 'photo.png')] } })
    const big = new File(['x'], 'big.pdf')
    Object.defineProperty(big, 'size', { value: 6 * 1024 * 1024 })
    fireEvent.change(input, { target: { files: [big] } })
    expect(api.uploadDocument).not.toHaveBeenCalled()
    expect(await screen.findByText('That file is larger than 5 MB.')).toBeInTheDocument()

    const good = new File(['hello'], 'guide.MD')
    fireEvent.change(input, { target: { files: [good] } })
    await waitFor(() => expect(api.uploadDocument).toHaveBeenCalledWith(good))
  })

  it('shows the empty state, and an error with a retry', async () => {
    api.listDocuments.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ data: { items: [] } })
    setup()
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load your documents.')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('No documents yet')).toBeInTheDocument()
  })
})
