import { Link, Route, Routes } from 'react-router-dom'
import { ArrowLeft, Compass } from 'lucide-react'

import { AppLayout } from './components/AppLayout'
import { NewTranscriptionPage } from './pages/NewTranscriptionPage'
import { LibraryPage } from './pages/LibraryPage'
import { TranscriptionDetailPage } from './pages/TranscriptionDetailPage'
import { AiSettingsPage } from './pages/AiSettingsPage'
import { FoldersPage } from './pages/FoldersPage'
import { buttonClasses } from './components/Button'

function NotFoundPage() {
  return (
    <div className="surface mx-auto mt-20 flex max-w-lg flex-col items-center px-6 py-14 text-center">
      <span className="grid size-14 place-items-center rounded-2xl bg-brand-soft text-brand">
        <Compass className="size-6" />
      </span>
      <p className="mt-5 font-mono text-[10px] font-semibold uppercase tracking-[0.2em] text-ink-faint">
        Erreur 404
      </p>
      <h1 className="mt-2 text-[22px] font-bold text-ink">Cette page n’existe pas</h1>
      <p className="mt-2 max-w-sm text-[12.5px] leading-6 text-ink-muted">
        Le lien est peut-être obsolète. Revenez à votre espace de transcription.
      </p>
      <Link to="/" className={buttonClasses({ className: 'mt-6' })}>
        <ArrowLeft className="size-4" />
        Nouvelle transcription
      </Link>
    </div>
  )
}

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<NewTranscriptionPage />} />
        <Route path="transcriptions" element={<LibraryPage />} />
        <Route path="transcriptions/:id" element={<TranscriptionDetailPage />} />
        <Route path="reglages-ia" element={<AiSettingsPage />} />
        <Route path="dossiers" element={<FoldersPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  )
}
