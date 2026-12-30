import { Toaster } from 'sonner'

import { useTheme } from '../lib/theme'

export function AppToaster() {
  const { theme } = useTheme()

  return (
    <Toaster
      theme={theme}
      position="top-right"
      closeButton
      toastOptions={{
        style: {
          borderRadius: '14px',
          border: '1px solid rgb(var(--line-rgb))',
          boxShadow: 'var(--shadow-lift)',
          fontFamily: 'Inter Variable, Inter, sans-serif',
          background: 'rgb(var(--surface-rgb))',
          color: 'rgb(var(--ink-rgb))',
        },
      }}
    />
  )
}
