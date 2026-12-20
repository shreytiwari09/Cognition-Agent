import { Icon, Spinner } from './ui'

export default function ErrorBanner({ message, onRetry, busy = false }: { message: string; onRetry: () => void; busy?: boolean }) {
  return (
    <div role="alert" className="rounded-2xl bg-overdue-bg text-overdue px-5 py-3 mb-6 text-body-md flex items-center gap-3">
      <Icon name="error" size={18} /><span className="flex-1">{message}</span>
      <button type="button" onClick={onRetry} disabled={busy} className="btn btn-sm btn-outline">
        {busy && <Spinner size={14} />}{busy ? 'Retrying…' : 'Retry'}
      </button>
    </div>
  )
}
