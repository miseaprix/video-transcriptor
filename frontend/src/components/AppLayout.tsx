import { useEffect, useState } from 'react'
import { Outlet, useLocation } from 'react-router-dom'

import { DesktopSidebar, MobileSidebar, MobileTopbar, useSidebarCollapsed } from './Sidebar'
import { cn } from '../lib/utils'

export function AppLayout() {
  const location = useLocation()
  const [menuOpen, setMenuOpen] = useState(false)
  const [collapsed, toggleCollapsed] = useSidebarCollapsed()

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'auto' })
    setMenuOpen(false)
  }, [location.pathname])

  useEffect(() => {
    if (!menuOpen) return
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMenuOpen(false)
    }
    document.addEventListener('keydown', handleKey)
    return () => {
      document.body.style.overflow = previous
      document.removeEventListener('keydown', handleKey)
    }
  }, [menuOpen])

  return (
    <div className="min-h-screen">
      <DesktopSidebar collapsed={collapsed} onToggleCollapsed={toggleCollapsed} />
      <MobileTopbar onMenu={() => setMenuOpen(true)} />
      <MobileSidebar open={menuOpen} onClose={() => setMenuOpen(false)} />
      <main
        className={cn(
          'transition-[padding] duration-200 ease-out',
          collapsed ? 'lg:pl-[72px]' : 'lg:pl-[264px]',
        )}
      >
        <div className="mx-auto min-h-screen max-w-[1440px] px-4 py-7 sm:px-6 sm:py-9 lg:px-10 lg:py-10">
          <Outlet />
        </div>
      </main>
    </div>
  )
}
