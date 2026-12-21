import { useDemoStart } from '../hooks/useDemoStart'
import { Icon } from './ui'
import GoldenButton from './GoldenButton'

// Secondary "Explore the live demo" entry used on the landing page and the login screen
export default function DemoButton({ className = '', fullWidth = false, golden = false }: { className?: string; fullWidth?: boolean; golden?: boolean }) {
  const { start, loading, error } = useDemoStart()
  return (
    <div className={`flex flex-col gap-2 ${className}`}>
      {golden ? (
        <GoldenButton onClick={start} disabled={loading} className="btn-golden-quiet">
          {loading ? 'Preparing your demo workspace…' : 'Explore the live demo'}
          <Icon name={loading ? 'progress_activity' : 'arrow_forward'} size={18} className={loading ? 'anim-spin' : ''} />
        </GoldenButton>
      ) : (
        <button type="button" onClick={start} disabled={loading} className={`btn btn-secondary ${fullWidth ? 'w-full' : ''}`}>
          <Icon name={loading ? 'progress_activity' : 'science'} size={18} className={loading ? 'anim-spin' : ''} />
          {loading ? 'Preparing your demo workspace…' : 'Explore the live demo'}
        </button>
      )}
      {error && (
        <div role="alert" className="rounded-2xl bg-overdue-bg text-overdue px-4 py-2.5 text-body-sm flex items-center gap-2 max-w-sm">
          <Icon name="error" size={16} className="shrink-0" /><span className="flex-1">{error}</span>
          <button type="button" onClick={start} disabled={loading} className="font-semibold underline shrink-0">Try again</button>
        </div>
      )}
    </div>
  )
}
