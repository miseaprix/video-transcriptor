import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  type ReactNode,
} from 'react'
import { useQuery } from '@tanstack/react-query'

import { getConfig } from './api'
import { useTheme } from './theme'
import type { AppConfig } from './types'

const fallbackConfig: AppConfig = {
  app_name: 'Transcribe',
  app_tagline: 'Studio de transcription',
  logo_url: null,
  colors: {
    primary: '#5955E8',
    secondary: '#8CA8F7',
    soft: '#EEEDFF',
    ink: '#17172D',
  },
  limits: {
    max_file_size_mb: 2048,
    max_file_size_bytes: 2048 * 1024 * 1024,
    max_duration_minutes: 180,
    max_youtube_height: 1080,
  },
  accepted_formats: ['MP4', 'MKV', 'WEBM', 'MOV', 'AVI'],
  engine: {
    engine: 'detecting',
    engine_label: 'Détection du moteur',
    device: 'auto',
    available: true,
    model: 'auto',
    model_cached: false,
    model_status: 'not_cached',
    reason: 'Détection en cours…',
    local_only: true,
  },
  ai: { configured: false, locality: 'machine', hosts: [], outside_hosts: [], relay_host: null },
  local_only: true,
}

interface ConfigContextValue {
  config: AppConfig
  isLoading: boolean
  isOffline: boolean
}

const ConfigContext = createContext<ConfigContextValue>({
  config: fallbackConfig,
  isLoading: true,
  isOffline: false,
})

const HEX_RE = /^#[0-9a-f]{6}$/i

function safeColor(value: string | undefined, fallback: string): string {
  return value && HEX_RE.test(value) ? value : fallback
}

function hexToRgbTriplet(hex: string): string {
  return `${parseInt(hex.slice(1, 3), 16)} ${parseInt(hex.slice(3, 5), 16)} ${parseInt(hex.slice(5, 7), 16)}`
}

function applyFavicon(primary: string, secondary: string) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop stop-color="${primary}"/><stop offset="1" stop-color="${secondary}"/></linearGradient></defs><rect width="64" height="64" rx="18" fill="url(#g)"/><g stroke="white" stroke-width="4" stroke-linecap="round"><path d="M16 28v8"/><path d="M24 22v20"/><path d="M32 16v32"/><path d="M40 23v18"/><path d="M48 28v8"/></g></svg>`
  let link = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
  if (!link) {
    link = document.createElement('link')
    link.rel = 'icon'
    document.head.appendChild(link)
  }
  link.type = 'image/svg+xml'
  link.href = `data:image/svg+xml,${encodeURIComponent(svg)}`
}

export function ConfigProvider({ children }: { children: ReactNode }) {
  const { theme } = useTheme()
  const query = useQuery({
    queryKey: ['config'],
    queryFn: getConfig,
    staleTime: 60_000,
  })

  const config = query.data ?? fallbackConfig

  useEffect(() => {
    const root = document.documentElement
    const primary = safeColor(config.colors.primary, '#5955E8')
    const secondary = safeColor(config.colors.secondary, '#8CA8F7')
    const soft = safeColor(config.colors.soft, '#EEEDFF')
    const ink = safeColor(config.colors.ink, '#17172D')
    root.style.setProperty('--brand', primary)
    root.style.setProperty('--brand-rgb', hexToRgbTriplet(primary))
    root.style.setProperty('--brand-secondary', secondary)
    root.style.setProperty(
      '--brand-soft',
      theme === 'dark' ? `rgb(${hexToRgbTriplet(primary)} / 0.18)` : soft,
    )
    root.style.setProperty('--brand-ink', theme === 'dark' ? '#F4F4FA' : ink)
    document.title = `${config.app_name} — ${config.app_tagline}`
    applyFavicon(primary, secondary)
  }, [config, theme])

  const value = useMemo<ConfigContextValue>(
    () => ({
      config,
      isLoading: query.isLoading,
      isOffline: query.isError,
    }),
    [config, query.isLoading, query.isError],
  )

  return <ConfigContext.Provider value={value}>{children}</ConfigContext.Provider>
}

export function useConfig() {
  return useContext(ConfigContext)
}
