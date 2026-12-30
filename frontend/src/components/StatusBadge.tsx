import { AlertTriangle, Check, LoaderCircle } from 'lucide-react'

import { cn } from '../lib/utils'
import type { TranscriptionStatus } from '../lib/types'

const config: Record<
  TranscriptionStatus,
  { label: string; className: string; icon: 'spinner' | 'check' | 'alert' }
> = {
  completed: {
    label: 'Transcrite',
    className: 'border-success-line bg-success-soft text-success',
    icon: 'check',
  },
  processing: {
    label: 'En cours',
    className: 'border-brand/30 bg-brand-soft text-brand-700 dark:text-brand-200',
    icon: 'spinner',
  },
  queued: {
    label: 'En attente',
    className: 'border-line bg-surface-muted text-ink-soft',
    icon: 'spinner',
  },
  failed: {
    label: 'Erreur',
    className: 'border-danger-line bg-danger-soft text-danger',
    icon: 'alert',
  },
}

export function StatusBadge({
  status,
  className,
  compact = false,
}: {
  status: TranscriptionStatus
  className?: string
  compact?: boolean
}) {
  const item = config[status]
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border font-semibold',
        compact ? 'px-2 py-1 text-[10px]' : 'px-2.5 py-1 text-[11px]',
        item.className,
        className,
      )}
    >
      {item.icon === 'spinner' ? (
        <LoaderCircle className="size-3 animate-spin" />
      ) : item.icon === 'check' ? (
        <Check className="size-3" strokeWidth={2.8} />
      ) : (
        <AlertTriangle className="size-3" />
      )}
      {item.label}
    </span>
  )
}
