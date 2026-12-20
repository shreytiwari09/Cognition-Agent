import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ChatPanel } from './MeetingDetail'

const api = vi.hoisted(() => ({ chatMeeting: vi.fn() }))
vi.mock('../api', () => api)
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({}) }))

describe('meeting chat', () => {
  it('sends the earlier turns with a follow-up, leaving out the greeting and failed questions', async () => {
    Element.prototype.scrollIntoView = vi.fn()
    api.chatMeeting
      .mockResolvedValueOnce({ data: { response: 'Yes, on Friday.' } })
      .mockRejectedValueOnce(new Error('down'))
      .mockResolvedValueOnce({ data: { response: 'Rahul.' } })
    render(<ChatPanel meetingId="m1" />)
    const user = userEvent.setup()
    const ask = async (q: string) => user.type(screen.getByRole('textbox'), `${q}{Enter}`)

    await ask('Was the webhook discussed?')
    await screen.findByText('Yes, on Friday.')
    await ask('This one fails')
    await screen.findByText(/could not answer/)
    await ask('Who owns it?')
    await screen.findByText('Rahul.')

    expect(api.chatMeeting).toHaveBeenNthCalledWith(1, 'm1', { message: 'Was the webhook discussed?', history: [] })
    expect(api.chatMeeting).toHaveBeenNthCalledWith(3, 'm1', {
      message: 'Who owns it?',
      history: [{ role: 'user', content: 'Was the webhook discussed?' }, { role: 'ai', content: 'Yes, on Friday.' }],
    })
  })
})
