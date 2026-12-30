import { AudioLines } from 'lucide-react'

import { cn } from '../lib/utils'

export function BrandMark({ className, logoUrl }: { className?: string; logoUrl?: string | null }) {
  return (
    <span
      className={cn(
        'relative grid size-10 shrink-0 place-items-center overflow-hidden rounded-[13px] bg-gradient-to-br from-brand via-[#6C67F1] to-brand-secondary text-white shadow-[0_10px_20px_-10px_rgba(89,85,232,0.85)]',
        className,
      )}
      aria-hidden
    >
      <span className="absolute inset-0 bg-[radial-gradient(circle_at_25%_10%,rgba(255,255,255,0.35),transparent_48%)]" />
      <AudioLines className="relative size-5" strokeWidth={2.3} />
      {logoUrl ? (
        <img
          src={logoUrl}
          alt=""
          className="absolute inset-0 size-full bg-surface object-contain p-1.5"
        />
      ) : null}
    </span>
  )
}

export function Brand({
  name,
  tagline,
  className,
  markClassName,
  logoUrl,
}: {
  name: string
  tagline: string
  className?: string
  markClassName?: string
  logoUrl?: string | null
}) {
  return (
    <div className={cn('flex items-center gap-3', className)}>
      <BrandMark className={markClassName} logoUrl={logoUrl} />
      <div className="min-w-0">
        <div className="truncate font-display text-[17px] font-extrabold leading-tight tracking-[-0.03em] text-ink">
          {name}
        </div>
        <div className="truncate text-[11px] font-medium text-ink-muted">{tagline}</div>
      </div>
    </div>
  )
}
