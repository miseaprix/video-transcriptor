import { useState } from 'react'
import { NavLink } from 'react-router-dom'
import {
  ArrowUpRight,
  AudioLines,
  Bot,
  CheckCircle2,
  Cpu,
  FolderOpen,
  Library,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  ServerCrash,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react'

import { Brand, BrandMark } from './Brand'
import { ThemeToggle } from './ThemeToggle'
import { useConfig } from '../lib/config'
import { useEngineStatus } from '../hooks/useEngineStatus'
import { cn } from '../lib/utils'

const navItems = [
  {
    to: '/',
    label: 'Nouvelle transcription',
    icon: Plus,
    end: true,
  },
  {
    to: '/transcriptions',
    label: 'Mes transcriptions',
    icon: Library,
    end: false,
  },
  {
    to: '/dossiers',
    label: 'Dossiers',
    icon: FolderOpen,
    end: false,
  },
  {
    to: '/reglages-ia',
    label: 'Réglages IA',
    icon: Bot,
    end: false,
  },
]

function EngineCard({ compact = false }: { compact?: boolean }) {
  const { config } = useConfig()
  const { data: engine, isError } = useEngineStatus()
  const resolved = isError ? null : (engine ?? config.engine)

  const state = !resolved?.available
    ? {
        dot: 'bg-danger',
        label: 'Indisponible',
        pill: 'bg-danger-soft text-danger',
        helper: resolved?.reason ?? 'Moteur non détecté',
      }
    : resolved.model_status === 'downloading'
      ? {
          dot: 'bg-warning animate-pulse',
          label: 'Modèle en cours de téléchargement',
          pill: 'bg-warning-soft text-warning',
          helper: 'Premier traitement en cours',
        }
      : resolved.model_cached
        ? {
            dot: 'bg-success',
            label: 'Modèle en cache',
            pill: 'bg-success-soft text-success',
            helper: 'Prêt hors ligne',
          }
        : {
            dot: 'bg-warning',
            label: 'Téléchargement au 1er usage',
            pill: 'bg-warning-soft text-warning',
            helper: 'Le modèle sera mis en cache',
          }

  const device =
    resolved?.device === 'cuda'
      ? 'GPU CUDA'
      : resolved?.device === 'metal'
        ? 'Apple Metal'
        : resolved?.device === 'cpu'
          ? 'Processeur'
          : 'Détection'

  if (compact) {
    const summary = `Services : ${resolved?.available ? `${resolved.engine_label}, ${state.label.toLowerCase()}` : state.helper}`
    return (
      <span
        title={summary}
        className="relative mx-auto grid size-10 place-items-center rounded-xl text-ink-muted"
      >
        <Cpu className="size-[17px]" strokeWidth={2.2} aria-hidden />
        <span className={cn('absolute right-2 top-2 size-1.5 rounded-full', state.dot)} />
        <span className="sr-only">{summary}</span>
      </span>
    )
  }

  return (
    <section className="rounded-2xl border border-line bg-surface/90 p-3.5 shadow-[0_12px_30px_-28px_rgba(38,37,84,0.5)]">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-[11px] font-bold uppercase tracking-[0.13em] text-ink-muted">
          <span className={cn('size-1.5 rounded-full', state.dot)} />
          Services prêts
        </div>
        <Sparkles className="size-3.5 text-brand" />
      </div>

      {!resolved || !resolved.available ? (
        <div className="mt-3 flex items-start gap-2.5 rounded-xl bg-danger-soft p-2.5 text-[12px] leading-5 text-danger">
          <ServerCrash className="mt-0.5 size-4 shrink-0" />
          <span>
            {isError
              ? 'Backend injoignable. Vérifiez le service.'
              : (resolved?.reason ?? 'Aucun moteur de transcription installé.')}
          </span>
        </div>
      ) : (
        <>
          <div className="mt-3 flex items-center gap-2.5">
            <span className="grid size-8 shrink-0 place-items-center rounded-[10px] bg-brand-soft text-brand-700">
              <Cpu className="size-4" />
            </span>
            <div className="min-w-0">
              <div className="truncate text-[13px] font-bold text-ink" title={resolved.engine_label}>
                {resolved.engine_label}
              </div>
              <div className="text-[10.5px] font-medium text-ink-muted">
                {device} · 100 % local
              </div>
            </div>
          </div>

          <div className="mt-3 rounded-xl bg-surface-soft p-2.5">
            <div className="text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
              Modèle
            </div>
            <div
              className="mt-0.5 truncate font-mono text-[11.5px] font-medium text-ink-soft"
              title={resolved.model}
            >
              {resolved.model}
            </div>
            <div
              className={cn(
                'mt-2 inline-flex items-center gap-1.5 rounded-full px-2 py-1 text-[10px] font-semibold',
                state.pill,
              )}
            >
              {resolved.model_cached ? (
                <CheckCircle2 className="size-3" />
              ) : (
                <span className="size-1.5 rounded-full bg-current" />
              )}
              {state.label}
            </div>
          </div>
          <p className="mt-2.5 flex items-center gap-1 text-[10.5px] text-ink-muted">
            <span className="size-1 rounded-full bg-success" />
            {state.helper}
          </p>
        </>
      )}
    </section>
  )
}

/** Says where the data really goes, depending on the configured AI service. */
function PrivacyCard({ compact = false }: { compact?: boolean }) {
  const { config } = useConfig()
  const { locality, hosts, outside_hosts: outside, relay_host: relay } = config.ai
  const external = locality === 'external' || locality === 'unknown'
  const host = hosts.join(', ')

  if (compact) {
    const warn = external || relay
    const label = external
      ? 'IA hors de votre réseau'
      : relay
        ? 'IA avec ses propres sources'
        : locality === 'network'
          ? 'Dans votre réseau privé'
          : '100 % local'
    const Icon = warn ? ShieldAlert : ShieldCheck
    return (
      <span
        data-testid="privacy-card"
        title={label}
        className={cn(
          'mx-auto grid size-10 place-items-center rounded-xl',
          warn ? 'bg-warning-soft text-warning' : 'text-brand',
        )}
      >
        <Icon className="size-[17px]" aria-hidden />
        <span className="sr-only">{label}</span>
      </span>
    )
  }

  if (external || relay) {
    return (
      <div
        data-testid="privacy-card"
        className="mt-2.5 rounded-2xl border border-warning-line bg-warning-soft p-3.5"
      >
        <div className="flex items-center gap-2">
          <ShieldAlert className="size-4 shrink-0 text-warning" />
          <span className="text-[12px] font-bold text-ink">
            {external ? 'IA hors de votre réseau' : 'IA avec ses propres sources'}
          </span>
        </div>
        <p className="mt-2 break-words text-[11px] leading-[1.55] text-ink-soft">
          Le compte-rendu, les actions ou le chat envoient le texte des transcriptions à{' '}
          <strong className="font-semibold">{host}</strong>.{' '}
          {external && outside.length < hosts.length
            ? `Hors de votre réseau : ${outside.join(', ')}. `
            : null}
          {relay
            ? `Le chat passe par ${relay}, qui a ses propres sources et peut le transmettre ailleurs. `
            : null}
          Les vidéos et l’audio restent sur le serveur.
        </p>
      </div>
    )
  }
  return (
    <div
      data-testid="privacy-card"
      className="mt-2.5 rounded-2xl bg-[linear-gradient(145deg,#F1F0FF_0%,#F8F8FF_55%,#EEF4FF_100%)] p-3.5 ring-1 ring-inset ring-line/60 dark:bg-[linear-gradient(145deg,#18192B_0%,#151624_55%,#141A29_100%)] dark:ring-line/60/5"
    >
      <div className="flex items-center gap-2">
        <span className="grid size-7 place-items-center rounded-lg bg-surface text-brand shadow-sm">
          <ShieldCheck className="size-4" />
        </span>
        <span className="text-[12px] font-bold text-ink">
          {locality === 'network' ? 'Dans votre réseau privé' : '100 % local'}
        </span>
      </div>
      <p className="mt-2 break-words text-[11px] leading-[1.55] text-ink-soft">
        {locality === 'network'
          ? `Aucune API cloud. Seul le texte des transcriptions est envoyé, pour l’IA, à ${host} sur votre réseau.`
          : 'Aucune API cloud. Vos vidéos, votre audio et vos transcriptions restent sur cet appareil.'}
      </p>
    </div>
  )
}

export function SidebarContent({
  onNavigate,
  collapsed = false,
  onToggleCollapsed,
}: {
  onNavigate?: () => void
  collapsed?: boolean
  onToggleCollapsed?: () => void
}) {
  const { config } = useConfig()
  const toggleLabel = collapsed ? 'Déplier la colonne' : 'Replier la colonne'

  return (
    <div
      className={cn(
        'no-scrollbar flex h-full flex-col overflow-y-auto overflow-x-hidden pb-4 pt-5',
        collapsed ? 'px-3' : 'px-4',
      )}
    >
      <div
        className={cn(
          'flex gap-2',
          collapsed ? 'flex-col items-center' : 'items-center justify-between px-2',
        )}
      >
        {collapsed ? (
          <BrandMark logoUrl={config.logo_url} />
        ) : (
          <Brand
            name={config.app_name}
            tagline={config.app_tagline}
            logoUrl={config.logo_url}
            className="min-w-0"
          />
        )}
        {onToggleCollapsed ? (
          <button
            type="button"
            onClick={onToggleCollapsed}
            aria-label={toggleLabel}
            aria-expanded={!collapsed}
            aria-controls="desktop-sidebar"
            title={toggleLabel}
            className="grid size-8 shrink-0 place-items-center rounded-lg text-ink-muted transition hover:bg-surface-muted hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand"
          >
            {collapsed ? (
              <PanelLeftOpen className="size-[18px]" aria-hidden />
            ) : (
              <PanelLeftClose className="size-[18px]" aria-hidden />
            )}
          </button>
        ) : null}
      </div>

      {collapsed ? null : (
        <div className="mt-7 px-2 text-[10px] font-bold uppercase tracking-[0.16em] text-ink-faint">
          Espace de travail
        </div>
      )}
      <nav className={cn('space-y-1', collapsed ? 'mt-5' : 'mt-2')} aria-label="Navigation principale">
        {navItems.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            onClick={onNavigate}
            aria-label={collapsed ? label : undefined}
            title={collapsed ? label : undefined}
            className={({ isActive }) =>
              cn(
                'group flex items-center gap-3 rounded-xl py-2.5 text-[13px] font-semibold transition-all',
                collapsed ? 'justify-center px-0' : 'px-3',
                isActive
                  ? 'bg-brand-soft text-brand-800 shadow-[inset_0_0_0_1px_rgba(89,85,232,0.08)]'
                  : 'text-ink-soft hover:bg-surface-muted hover:text-ink',
              )
            }
          >
            {({ isActive }) => (
              <>
                <span
                  className={cn(
                    'grid size-7 shrink-0 place-items-center rounded-lg transition-colors',
                    isActive
                      ? 'bg-surface text-brand shadow-sm'
                      : 'bg-transparent text-ink-muted group-hover:text-ink-soft',
                  )}
                >
                  <Icon className="size-[17px]" strokeWidth={2.2} />
                </span>
                {collapsed ? null : (
                  <>
                    <span className="flex-1">{label}</span>
                    {isActive ? <span className="size-1.5 rounded-full bg-brand" /> : null}
                  </>
                )}
              </>
            )}
          </NavLink>
        ))}
      </nav>

      {collapsed ? (
        <div className="mt-auto flex flex-col items-center gap-2 border-t border-line pt-4">
          <EngineCard compact />
          <PrivacyCard compact />
          <ThemeToggle compact />
        </div>
      ) : (
        <>
          <div className="mt-7">
            <EngineCard />
          </div>

          <div className="mt-auto pt-6">
            <ThemeToggle />
            <PrivacyCard />
            <div className="mt-4 flex items-center gap-1.5 px-1 text-[10px] text-ink-faint">
              <AudioLines className="size-3" />
              {config.app_name}
              {COMMIT === 'dev' || !REPOSITORY ? (
                <span className="font-mono">{COMMIT}</span>
              ) : (
                <a
                  href={`${REPOSITORY}/commit/${COMMIT}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  title="Voir le commit déployé"
                  className="inline-flex items-center gap-0.5 font-mono transition hover:text-ink-soft"
                >
                  {COMMIT}
                  <ArrowUpRight className="size-3" />
                </a>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  )
}

// SHA court du commit, injecté au build (CI, scripts/deploy.sh) ; « dev » en local.
// Sans adresse de dépôt (export public), le commit s'affiche sans lien.
const COMMIT = import.meta.env.VITE_COMMIT || 'dev'
const REPOSITORY = ''

const COLLAPSED_STORAGE_KEY = 'transcribe-sidebar-collapsed'

/** Lu pendant le premier rendu : la colonne s’affiche directement dans l’état mémorisé. */
export function useSidebarCollapsed() {
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return window.localStorage.getItem(COLLAPSED_STORAGE_KEY) === '1'
    } catch {
      return false
    }
  })
  const toggle = () =>
    setCollapsed((value) => {
      try {
        window.localStorage.setItem(COLLAPSED_STORAGE_KEY, value ? '0' : '1')
      } catch {
        // Stockage bloqué : l’état vaut pour la session.
      }
      return !value
    })
  return [collapsed, toggle] as const
}

export function DesktopSidebar({
  collapsed,
  onToggleCollapsed,
}: {
  collapsed: boolean
  onToggleCollapsed: () => void
}) {
  return (
    <aside
      id="desktop-sidebar"
      className={cn(
        'fixed inset-y-0 left-0 z-40 hidden border-r border-line bg-surface/75 backdrop-blur-xl transition-[width] duration-200 ease-out lg:block',
        collapsed ? 'w-[72px]' : 'w-[264px]',
      )}
    >
      <SidebarContent collapsed={collapsed} onToggleCollapsed={onToggleCollapsed} />
    </aside>
  )
}

export function MobileSidebar({
  open,
  onClose,
}: {
  open: boolean
  onClose: () => void
}) {
  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 lg:hidden">
      <div
        className="absolute inset-0 animate-fade-in bg-overlay/45 dark:bg-overlay/70 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden
      />
      <aside className="relative h-full w-[290px] animate-[fade-up_0.25s_ease-out] border-r border-line bg-surface-soft shadow-2xl">
        <button
          type="button"
          onClick={onClose}
          className="absolute right-3 top-4 z-10 grid size-8 place-items-center rounded-lg bg-surface text-ink-muted shadow-sm ring-1 ring-line"
          aria-label="Fermer le menu"
        >
          <X className="size-4" />
        </button>
        <SidebarContent onNavigate={onClose} />
      </aside>
    </div>
  )
}

export function MobileTopbar({ onMenu }: { onMenu: () => void }) {
  const { config } = useConfig()
  return (
    <header className="sticky top-0 z-30 border-b border-line bg-canvas/85 backdrop-blur-xl lg:hidden">
      <div className="flex h-16 items-center justify-between px-4 sm:px-6">
        <div className="flex items-center gap-2.5">
          <BrandMark className="size-9 rounded-xl" logoUrl={config.logo_url} />
          <div>
            <div className="font-display text-[15px] font-extrabold tracking-[-0.03em]">
              {config.app_name}
            </div>
            <div className="text-[10px] text-ink-muted">{config.app_tagline}</div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <ThemeToggle compact />
          <button
            type="button"
            onClick={onMenu}
            className="grid size-10 place-items-center rounded-xl border border-line bg-surface text-ink-soft shadow-sm"
            aria-label="Ouvrir le menu"
          >
            <span className="flex flex-col gap-1">
              <span className="block h-0.5 w-4 rounded-full bg-current" />
              <span className="block h-0.5 w-4 rounded-full bg-current" />
              <span className="block h-0.5 w-3 rounded-full bg-current" />
            </span>
          </button>
        </div>
      </div>
    </header>
  )
}
