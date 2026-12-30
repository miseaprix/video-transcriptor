import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import {
  AlertCircle,
  Archive,
  CheckCircle2,
  Clock3,
  FolderOpen,
  KeyRound,
  Library,
  Link2,
  Pencil,
  Plus,
  Send,
  Trash2,
  Unlink,
} from 'lucide-react'

import {
  ApiError,
  createFolder,
  createOpenWebUIBase,
  deleteFolder,
  getAiSettings,
  getOpenWebUI,
  getSkul,
  linkFolder,
  renameFolder,
  saveSkul,
  sendFolder,
  setFolderSkul,
  testSkul,
} from '../lib/api'
import type { Folder } from '../lib/types'
import { Button } from '../components/Button'
import { Modal } from '../components/Modal'
import { selectClasses, useFolders } from '../components/Folders'

const inputClasses =
  'h-10 w-full rounded-xl border border-line bg-surface-soft px-3 text-[13px] text-ink outline-none transition placeholder:text-ink-faint focus:border-brand/50 focus:bg-surface focus:ring-4 focus:ring-brand/10'
const labelClasses = 'text-[11px] font-bold uppercase tracking-[0.1em] text-ink-muted'
const NEW_BASE = '__new__'

function useAction() {
  const queryClient = useQueryClient()
  const [busy, setBusy] = useState(false)
  const run = async (action: () => Promise<Folder[] | unknown>, failure: string) => {
    setBusy(true)
    try {
      const result = await action()
      if (Array.isArray(result)) queryClient.setQueryData(['folders'], result)
      await queryClient.invalidateQueries({ queryKey: ['transcriptions'] })
      return true
    } catch (error) {
      toast.error(failure, {
        description: error instanceof ApiError ? error.message : 'Une erreur inattendue est survenue.',
      })
      return false
    } finally {
      setBusy(false)
    }
  }
  return { busy, run }
}

function LinkForm({ folder, onDone }: { folder: Folder; onDone: () => void }) {
  const settings = useQuery({ queryKey: ['ai-settings'], queryFn: getAiSettings })
  const profiles = (settings.data?.profiles ?? []).filter((item) => item.provider === 'openai')
  const [profileId, setProfileId] = useState<string>(folder.profile_id ?? '')
  const [baseId, setBaseId] = useState<string>(folder.knowledge_id ?? '')
  const [newBase, setNewBase] = useState(folder.name)
  const [model, setModel] = useState<string>(folder.model ?? '')
  const { busy, run } = useAction()
  const choices = useQuery({
    queryKey: ['openwebui', profileId],
    queryFn: () => getOpenWebUI(profileId),
    enabled: Boolean(profileId),
    retry: false,
  })

  if (settings.isSuccess && profiles.length === 0) {
    return (
      <p className="text-[12.5px] leading-6 text-ink-muted">
        Ajoutez d’abord dans les{' '}
        <Link to="/reglages-ia" className="font-semibold text-brand-700 hover:text-brand-800">
          réglages IA
        </Link>{' '}
        un paramétrage de type « compatible OpenAI » dont l’adresse mène à Open WebUI, par
        exemple <code>https://openwebui.exemple.fr/api</code>, avec sa clé API.
      </p>
    )
  }

  const save = async () => {
    let id = baseId
    let name = choices.data?.bases.find((item) => item.id === baseId)?.name ?? null
    if (baseId === NEW_BASE) {
      const created = await run(async () => {
        const base = await createOpenWebUIBase(profileId, newBase)
        id = base.id
        name = base.name
        return base
      }, 'Création de la base impossible')
      if (!created) return
    }
    const linked = await run(
      () =>
        linkFolder(folder.id, {
          profile_id: profileId,
          knowledge_id: id,
          knowledge_name: name,
          model: model || null,
        }),
      'Liaison impossible',
    )
    if (linked) {
      toast.success('Dossier relié à Open WebUI', {
        description: 'Ses transcriptions terminées vont y être envoyées.',
      })
      onDone()
    }
  }

  return (
    <div className="grid gap-3 sm:grid-cols-3">
      <div>
        <label className={labelClasses} htmlFor={`profile-${folder.id}`}>
          Paramétrage Open WebUI
        </label>
        <select
          id={`profile-${folder.id}`}
          className={`${selectClasses} mt-1.5`}
          value={profileId}
          onChange={(event) => {
            setProfileId(event.target.value)
            setBaseId('')
            setModel('')
          }}
        >
          <option value="">Choisir…</option>
          {profiles.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name} · {item.host}
            </option>
          ))}
        </select>
      </div>
      <div>
        <label className={labelClasses} htmlFor={`base-${folder.id}`}>
          Base de connaissances
        </label>
        <select
          id={`base-${folder.id}`}
          className={`${selectClasses} mt-1.5`}
          value={baseId}
          onChange={(event) => setBaseId(event.target.value)}
          disabled={!profileId || choices.isLoading || choices.isError}
        >
          <option value="">{choices.isLoading ? 'Chargement…' : 'Choisir…'}</option>
          {(choices.data?.bases ?? []).map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
          <option value={NEW_BASE}>Créer une nouvelle base…</option>
        </select>
        {baseId === NEW_BASE ? (
          <input
            className={`${inputClasses} mt-2`}
            value={newBase}
            onChange={(event) => setNewBase(event.target.value)}
            aria-label="Nom de la nouvelle base"
            maxLength={200}
          />
        ) : null}
      </div>
      <div>
        <label className={labelClasses} htmlFor={`model-${folder.id}`}>
          Modèle du chat
        </label>
        <select
          id={`model-${folder.id}`}
          className={`${selectClasses} mt-1.5`}
          value={model}
          onChange={(event) => setModel(event.target.value)}
          disabled={!profileId || choices.isLoading || choices.isError}
        >
          <option value="">Celui du paramétrage</option>
          {(choices.data?.models ?? []).map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </select>
      </div>
      {choices.isError ? (
        <p role="alert" className="flex gap-2 text-[12px] leading-5 text-danger sm:col-span-3">
          <AlertCircle className="mt-0.5 size-3.5 shrink-0" />
          {choices.error instanceof ApiError ? choices.error.message : 'Open WebUI ne répond pas.'}
        </p>
      ) : null}
      <div className="flex gap-2 sm:col-span-3">
        <Button
          size="sm"
          onClick={() => void save()}
          loading={busy}
          disabled={!profileId || !baseId || (baseId === NEW_BASE && !newBase.trim())}
        >
          <Link2 className="size-3.5" />
          Relier
        </Button>
        <Button size="sm" variant="ghost" onClick={onDone} disabled={busy}>
          Annuler
        </Button>
      </div>
    </div>
  )
}

function SyncCounts({ sync }: { sync: Folder['sync'] }) {
  return (
    <p className="flex flex-wrap gap-x-3 text-[11.5px] text-ink-muted">
      <span className="inline-flex items-center gap-1">
        <CheckCircle2 className="size-3 text-success" />
        {sync.sent} envoyée{sync.sent > 1 ? 's' : ''}
      </span>
      {sync.pending ? (
        <span className="inline-flex items-center gap-1">
          <Clock3 className="size-3 text-warning" />
          {sync.pending} en attente
        </span>
      ) : null}
      {sync.failed ? (
        <span className="inline-flex items-center gap-1 text-danger">
          <AlertCircle className="size-3" />
          {sync.failed} en échec
        </span>
      ) : null}
    </p>
  )
}

/** Address of Skul, its token (never shown again), and the address of Transcribe. */
function SkulSettingsCard() {
  const queryClient = useQueryClient()
  const settings = useQuery({ queryKey: ['skul'], queryFn: getSkul })
  const [url, setUrl] = useState<string | null>(null)
  const [publicUrl, setPublicUrl] = useState<string | null>(null)
  const [token, setToken] = useState('')
  const { busy, run } = useAction()
  const data = settings.data

  const save = async () => {
    const ok = await run(async () => {
      const result = await saveSkul({
        url: url ?? data?.url ?? '',
        public_url: publicUrl ?? data?.public_url ?? '',
        token: token || null,
      })
      queryClient.setQueryData(['skul'], result)
      return result
    }, 'Enregistrement impossible')
    if (ok) {
      setToken('')
      toast.success('Réglages Skul enregistrés')
    }
  }
  const test = () =>
    void run(testSkul, 'Skul ne répond pas').then(
      (ok) => ok && toast.success('Skul répond', { description: 'Le jeton est accepté.' }),
    )

  return (
    <details className="surface mt-6 p-4 sm:p-5" open={data ? !data.configured : false}>
      <summary className="flex cursor-pointer items-center gap-2.5">
        <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-surface-muted text-brand-700">
          <Library className="size-4" />
        </span>
        <span className="min-w-0">
          <span className="block text-[13px] font-bold text-ink">Skul</span>
          <span className="block text-[11px] text-ink-muted">
            {data?.configured
              ? `Connecté à ${new URL(data.url).host}`
              : 'Le coffre de notes : les dossiers qui l’activent y versent leurs comptes-rendus'}
          </span>
        </span>
      </summary>
      <form
        className="mt-4 grid gap-3 sm:grid-cols-2"
        onSubmit={(event) => {
          event.preventDefault()
          void save()
        }}
      >
        <div>
          <label className={labelClasses} htmlFor="skul-url">
            Adresse du serveur MCP
          </label>
          <input
            id="skul-url"
            className={`${inputClasses} mt-1.5`}
            value={url ?? data?.url ?? ''}
            onChange={(event) => setUrl(event.target.value)}
            placeholder="https://obsidian-mcp.exemple.fr/mcp"
          />
        </div>
        <div>
          <label className={labelClasses} htmlFor="skul-token">
            Jeton
          </label>
          <input
            id="skul-token"
            type="password"
            autoComplete="off"
            className={`${inputClasses} mt-1.5`}
            value={token}
            onChange={(event) => setToken(event.target.value)}
            placeholder={data?.has_token ? 'Jeton enregistré · laisser vide pour le garder' : 'Jeton bearer'}
          />
        </div>
        <div className="sm:col-span-2">
          <label className={labelClasses} htmlFor="skul-public">
            Adresse de Transcribe
          </label>
          <input
            id="skul-public"
            className={`${inputClasses} mt-1.5`}
            value={publicUrl ?? data?.public_url ?? ''}
            onChange={(event) => setPublicUrl(event.target.value)}
            placeholder="https://transcribe.exemple.fr"
          />
          <p className="mt-1.5 text-[11.5px] leading-5 text-ink-muted">
            Chaque note renvoie à sa transcription par cette adresse, qui l’identifie aussi : un
            nouveau compte-rendu met à jour la même note.
          </p>
        </div>
        <div className="flex gap-2 sm:col-span-2">
          <Button size="sm" type="submit" loading={busy}>
            <KeyRound className="size-3.5" />
            Enregistrer
          </Button>
          <Button size="sm" variant="secondary" type="button" onClick={test} disabled={busy || !data?.has_token}>
            Tester
          </Button>
        </div>
      </form>
    </details>
  )
}

function SkulForm({ folder, onDone }: { folder: Folder; onDone: () => void }) {
  const settings = useQuery({ queryKey: ['skul'], queryFn: getSkul })
  const [domain, setDomain] = useState(folder.skul.domain ?? 'personal')
  const [tags, setTags] = useState(folder.skul.tags.join(', '))
  const [link, setLink] = useState(folder.skul.link ?? '')
  const { busy, run } = useAction()

  const save = async () => {
    const ok = await run(
      () =>
        setFolderSkul(folder.id, {
          enabled: true,
          domain,
          tags: tags.split(/[,\s]+/).filter(Boolean),
          link: link.trim() || null,
        }),
      'Enregistrement impossible',
    )
    if (ok) {
      toast.success('Dossier relié à Skul', {
        description: 'Les comptes-rendus de ses réunions y seront versés.',
      })
      onDone()
    }
  }

  return (
    <div className="grid gap-3 sm:grid-cols-3">
      <div>
        <label className={labelClasses} htmlFor={`skul-domain-${folder.id}`}>
          Domaine
        </label>
        <select
          id={`skul-domain-${folder.id}`}
          className={`${selectClasses} mt-1.5`}
          value={domain}
          onChange={(event) => setDomain(event.target.value)}
        >
          {(settings.data?.domains ?? [domain]).map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </select>
      </div>
      <div>
        <label className={labelClasses} htmlFor={`skul-tags-${folder.id}`}>
          Étiquettes
        </label>
        <input
          id={`skul-tags-${folder.id}`}
          className={`${inputClasses} mt-1.5`}
          value={tags}
          onChange={(event) => setTags(event.target.value)}
          placeholder="alpha, reunion, transcribe"
        />
      </div>
      <div>
        <label className={labelClasses} htmlFor={`skul-link-${folder.id}`}>
          Page liée (facultatif)
        </label>
        <input
          id={`skul-link-${folder.id}`}
          className={`${inputClasses} mt-1.5`}
          value={link}
          onChange={(event) => setLink(event.target.value)}
          placeholder="wiki/projects/alpha/Index.md"
        />
      </div>
      <p className="text-[11.5px] leading-5 text-ink-muted sm:col-span-3">
        Seul le compte-rendu part : titre, date, durée, participants, résumé, décisions, actions
        et lien vers la transcription. La note va dans <code>wiki/sources/{domain}/</code>. La
        page liée doit déjà exister dans le coffre.
      </p>
      <div className="flex gap-2 sm:col-span-3">
        <Button size="sm" onClick={() => void save()} loading={busy}>
          <Library className="size-3.5" />
          Enregistrer
        </Button>
        <Button size="sm" variant="ghost" onClick={onDone} disabled={busy}>
          Annuler
        </Button>
      </div>
    </div>
  )
}

function SkulSection({ folder }: { folder: Folder }) {
  const [editing, setEditing] = useState(false)
  const { busy, run } = useAction()
  const skul = folder.skul

  if (editing) return <SkulForm folder={folder} onDone={() => setEditing(false)} />
  if (!skul.enabled) {
    return (
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-[12.5px] leading-6 text-ink-muted">Skul : comptes-rendus non versés.</p>
        <Button size="sm" variant="soft" onClick={() => setEditing(true)}>
          <Library className="size-3.5" />
          Verser dans Skul
        </Button>
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="text-[12.5px] leading-6 text-ink-soft">
        <p>
          Skul : <strong className="text-ink">wiki/sources/{skul.domain}</strong>
          {skul.tags.length ? (
            <>
              {' · '}
              {skul.tags.map((tag) => (
                <span key={tag} className="mr-1 rounded-md bg-surface-muted px-1.5 py-0.5 text-[11.5px] text-ink">
                  #{tag}
                </span>
              ))}
            </>
          ) : null}
          {skul.link ? (
            <>
              {' · '}lien vers <strong className="text-ink">{skul.link.split('/').pop()?.replace(/\.md$/, '')}</strong>
            </>
          ) : null}
        </p>
        <SyncCounts sync={folder.skul_sync} />
      </div>
      <div className="flex flex-wrap gap-1.5">
        <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
          Modifier
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          onClick={() =>
            void run(
              () => setFolderSkul(folder.id, { ...skul, enabled: false }),
              'Impossible de désactiver',
            )
          }
        >
          <Archive className="size-3.5" />
          Désactiver
        </Button>
      </div>
    </div>
  )
}

function FolderItem({ folder, onDelete }: { folder: Folder; onDelete: () => void }) {
  const [renaming, setRenaming] = useState(false)
  const [name, setName] = useState(folder.name)
  const [linking, setLinking] = useState(false)
  const { busy, run } = useAction()

  const rename = async () => {
    if (await run(() => renameFolder(folder.id, name), 'Renommage impossible')) setRenaming(false)
  }

  return (
    <li className="surface p-4 sm:p-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-brand-soft text-brand-700">
            <FolderOpen className="size-4" />
          </span>
          {renaming ? (
            <form
              className="flex gap-2"
              onSubmit={(event) => {
                event.preventDefault()
                void rename()
              }}
            >
              <input
                className={inputClasses}
                value={name}
                onChange={(event) => setName(event.target.value)}
                aria-label="Nouveau nom du dossier"
                maxLength={80}
                autoFocus
              />
              <Button size="sm" type="submit" loading={busy}>
                Renommer
              </Button>
            </form>
          ) : (
            <div className="min-w-0">
              <h2 className="truncate text-[15px] font-bold text-ink">{folder.name}</h2>
              <Link
                to={`/transcriptions?dossier=${encodeURIComponent(folder.id)}`}
                className="text-[11.5px] text-ink-muted"
              >
                {folder.count} transcription{folder.count > 1 ? 's' : ''}
              </Link>
            </div>
          )}
        </div>
        <div className="flex shrink-0 gap-1.5">
          <Button size="sm" variant="ghost" onClick={() => setRenaming(!renaming)} aria-label={`Renommer ${folder.name}`}>
            <Pencil className="size-3.5" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={onDelete}
            aria-label={`Supprimer ${folder.name}`}
            className="text-danger hover:bg-danger-soft hover:text-danger"
          >
            <Trash2 className="size-3.5" />
          </Button>
        </div>
      </div>

      <div className="mt-4 border-t border-line pt-4">
        {linking ? (
          <LinkForm folder={folder} onDone={() => setLinking(false)} />
        ) : folder.linked ? (
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="text-[12.5px] leading-6 text-ink-soft">
              <p>
                Base Open WebUI :{' '}
                <strong className="text-ink">{folder.knowledge_name ?? folder.knowledge_id}</strong>
                {' · '}chat avec{' '}
                <strong className="text-ink">{folder.model ?? 'le modèle du paramétrage'}</strong>
              </p>
              <SyncCounts sync={folder.sync} />
            </div>
            <div className="flex flex-wrap gap-1.5">
              <Button
                size="sm"
                variant="secondary"
                loading={busy}
                onClick={() =>
                  void run(() => sendFolder(folder.id), 'Envoi impossible').then(
                    (ok) => ok && toast.success('Envoi du dossier lancé'),
                  )
                }
              >
                <Send className="size-3.5" />
                Envoyer tout le dossier
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setLinking(true)}>
                Modifier
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() =>
                  void run(() => linkFolder(folder.id, { profile_id: null }), 'Impossible de délier')
                }
              >
                <Unlink className="size-3.5" />
                Délier
              </Button>
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-[12.5px] leading-6 text-ink-muted">
              Non relié : ses transcriptions restent sur cet appareil.
            </p>
            <Button size="sm" variant="soft" onClick={() => setLinking(true)}>
              <Link2 className="size-3.5" />
              Relier à une base Open WebUI
            </Button>
          </div>
        )}
      </div>
      <div className="mt-4 border-t border-line pt-4">
        <SkulSection folder={folder} />
      </div>
    </li>
  )
}

export function FoldersPage() {
  const folders = useFolders()
  const [name, setName] = useState('')
  const [target, setTarget] = useState<Folder | null>(null)
  const { busy, run } = useAction()

  const create = async () => {
    if (await run(() => createFolder(name), 'Création impossible')) setName('')
  }

  return (
    <div className="pb-10">
      <div className="animate-fade-up">
        <div className="eyebrow">
          <FolderOpen className="size-3" />
          Rangement
        </div>
        <h1 className="mt-5 text-[32px] font-extrabold leading-tight tracking-[-0.045em] text-ink sm:text-[40px]">
          Dossiers
        </h1>
        <p className="mt-2 max-w-2xl text-[13.5px] leading-6 text-ink-soft">
          Rangez vos réunions par sujet. Un dossier relié à une base de connaissances Open WebUI
          y copie chaque transcription terminée, avec son compte-rendu, pour que le chat
          s’appuie sur les réunions précédentes du même dossier, et seulement de celui-là. Un
          dossier qui active Skul y verse le compte-rendu de chaque réunion, sans la transcription.
        </p>
      </div>

      <SkulSettingsCard />

      <form
        className="mt-8 flex gap-2 rounded-2xl border border-line bg-surface/80 p-3"
        onSubmit={(event) => {
          event.preventDefault()
          void create()
        }}
      >
        <input
          className={inputClasses}
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="Nom du nouveau dossier, par exemple « Client A »"
          aria-label="Nom du nouveau dossier"
          maxLength={80}
        />
        <Button type="submit" loading={busy} disabled={!name.trim()} className="shrink-0">
          <Plus className="size-4" />
          Créer
        </Button>
      </form>

      {folders.data && folders.data.length === 0 ? (
        <p className="mt-6 text-center text-[12.5px] text-ink-muted">
          Aucun dossier. Les transcriptions sans dossier fonctionnent comme avant.
        </p>
      ) : null}
      <ul className="mt-5 space-y-4">
        {(folders.data ?? []).map((folder) => (
          <FolderItem key={folder.id} folder={folder} onDelete={() => setTarget(folder)} />
        ))}
      </ul>

      <Modal
        open={Boolean(target)}
        onClose={() => setTarget(null)}
        title="Supprimer ce dossier ?"
        description="Ses transcriptions restent dans la bibliothèque, sans dossier. Leurs copies sont retirées de la base Open WebUI, et leurs notes Skul archivées."
        tone="danger"
        footer={
          <>
            <Button variant="secondary" onClick={() => setTarget(null)}>
              Annuler
            </Button>
            <Button
              variant="danger"
              loading={busy}
              onClick={() =>
                void run(() => deleteFolder(target!.id), 'Suppression impossible').then(() =>
                  setTarget(null),
                )
              }
            >
              <Trash2 className="size-4" />
              Supprimer le dossier
            </Button>
          </>
        }
      >
        {target ? (
          <p className="text-[12.5px] font-semibold text-ink">{target.name}</p>
        ) : null}
      </Modal>
    </div>
  )
}
