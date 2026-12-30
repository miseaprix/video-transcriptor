import { Moon, Sun } from 'lucide-react'

import { useTheme } from '../lib/theme'
import { cn } from '../lib/utils'

/** Un seul bouton qui montre le mode courant et bascule vers l’autre. */
export function ThemeToggle({
  compact = false,
  className,
}: {
  compact?: boolean
  className?: string
}) {
  const { theme, toggleTheme } = useTheme()
  const isDark = theme === 'dark'
  // Le libellé annonce l’action ; pas d’aria-pressed en plus, il contredirait un libellé qui change.
  const label = isDark ? 'Passer en mode clair' : 'Passer en mode sombre'
  const Icon = isDark ? Moon : Sun

  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-label={label}
      title={label}
      className={cn(
        compact
          ? 'grid size-10 place-items-center rounded-xl border border-line bg-surface text-ink-soft shadow-sm'
          : 'flex w-full items-center gap-2.5 rounded-xl border border-line bg-surface-soft px-3 py-2.5 text-left hover:border-line-strong',
        'transition hover:bg-surface-muted hover:text-ink',
        className,
      )}
    >
      {compact ? (
        <Icon className="size-[18px]" aria-hidden />
      ) : (
        <>
          <span className="grid size-7 place-items-center rounded-lg bg-surface text-brand shadow-sm ring-1 ring-line">
            <Icon className="size-3.5" aria-hidden />
          </span>
          <span className="text-[11.5px] font-semibold text-ink-soft">
            {isDark ? 'Mode sombre' : 'Mode clair'}
          </span>
        </>
      )}
    </button>
  )
}
