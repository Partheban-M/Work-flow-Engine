// Integrated mode store. Same surface as the demo Store, so the windows, the
// preload API and the screens do not change.
//
// Workflow state is read from and written to the Python workflow service only.
// The one file written here is the device profile (names, family, partner
// profiles, preferences): the service has no people yet. It holds no task state.
import { promises as fs } from 'node:fs'
import path from 'node:path'
import type { Action, DispatchResult, WorkflowData } from '@shared/types'
import { BackendClient } from '@shared/backend/client'
import { IntegratedBackend, applyProfileAction, checkProfile, emptyProfile, routeOf, type LocalProfile } from '@shared/backend/integrated'
import { uiError } from '@shared/backend/mapping'
import { EngineError } from '@shared/engine/util'
import { t } from '@shared/strings'

const FILE_NAME = 'integrated_profile.json'
const LOCK_WAIT_MS = 4000
const LOCK_STALE_MS = 8000

const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms))

export class BackendStore {
  readonly dir: string
  readonly file: string
  private readonly lock: string
  private readonly appKind: string
  private readonly backend: IntegratedBackend
  private readonly pollMs: number
  private poll: NodeJS.Timeout | null = null
  private polling = false
  private revision = 0
  private digest = ''
  private onChange: ((data: WorkflowData) => void) | null = null

  constructor(dir: string, appKind: string, backendUrl: string, pollMs = 2000) {
    this.dir = dir
    this.file = path.join(dir, FILE_NAME)
    this.lock = `${this.file}.lock`
    this.appKind = appKind
    this.backend = new IntegratedBackend(new BackendClient({ baseUrl: backendUrl }))
    this.pollMs = Math.max(500, pollMs)
  }

  get attachmentsDir(): string {
    return path.join(this.dir, 'attachments')
  }

  async init(): Promise<void> {
    await fs.mkdir(this.attachmentsDir, { recursive: true })
  }

  private async readProfile(): Promise<LocalProfile> {
    let text: string
    try {
      text = await fs.readFile(this.file, 'utf8')
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') return emptyProfile()
      throw error
    }
    const parsed: unknown = JSON.parse(text)
    const problem = checkProfile(parsed)
    if (problem) throw new Error(`${this.file}: ${problem}`)
    return parsed as LocalProfile
  }

  private async writeProfile(profile: LocalProfile): Promise<void> {
    const tmp = `${this.file}.${process.pid}.tmp`
    const handle = await fs.open(tmp, 'w')
    try {
      await handle.writeFile(JSON.stringify(profile, null, 2) + '\n', 'utf8')
      await handle.sync()
    } finally {
      await handle.close()
    }
    await fs.rename(tmp, this.file)
  }

  /** The customer app and the partner app share the profile file, so changes take a lock. */
  private async withLock<T>(fn: () => Promise<T>): Promise<T> {
    const started = Date.now()
    for (;;) {
      try {
        const handle = await fs.open(this.lock, 'wx')
        await handle.writeFile(String(process.pid))
        await handle.close()
        break
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error
        try {
          const stat = await fs.stat(this.lock)
          if (Date.now() - stat.mtimeMs > LOCK_STALE_MS) await fs.rm(this.lock, { force: true })
        } catch {
          /* the other app just released it */
        }
        if (Date.now() - started > LOCK_WAIT_MS) throw new Error('lock timeout')
        await sleep(25)
      }
    }
    try {
      return await fn()
    } finally {
      await fs.rm(this.lock, { force: true })
    }
  }

  private async changeProfile<T>(fn: (profile: LocalProfile) => T): Promise<T> {
    return this.withLock(async () => {
      const profile = await this.readProfile()
      const result = fn(profile)
      await this.writeProfile(profile)
      return result
    })
  }

  /** Device profile plus the newest state of the service. Never throws for a service that is down. */
  async read(): Promise<WorkflowData> {
    const [profile, snapshot] = await Promise.all([this.readProfile(), this.backend.snapshot()])
    const data = this.backend.compose(profile, snapshot, this.revision, this.appKind)
    const { meta, ...rest } = data
    const digest = JSON.stringify({ rest, reachable: meta.backend?.reachable, error: meta.backend?.error })
    if (digest !== this.digest) {
      this.digest = digest
      this.revision += 1
    }
    data.meta.revision = this.revision
    return data
  }

  async dispatch(action: Action): Promise<DispatchResult> {
    try {
      const route = routeOf(action)
      if (route === 'unsupported') return { ok: false, error: uiError('not_in_backend') }
      let created: string | undefined
      if (route === 'profile') {
        created = (await this.changeProfile((profile) => applyProfileAction(profile, action, new Date().toISOString()))).created_id
      } else if (route === 'workflow') {
        const outcome = await this.backend.run(action)
        if (!outcome.ok) {
          // the screens still get the newest state, for example after a conflict
          void this.check()
          return outcome
        }
        if (outcome.profile) await this.changeProfile(outcome.profile)
        created = outcome.created_id
      }
      const data = await this.read()
      return { ok: true, data, created_id: created }
    } catch (error) {
      if (error instanceof EngineError) return { ok: false, error: { code: error.code, message: error.message, next_step: error.next_step } }
      console.error('[backend-store] dispatch failed', error)
      return { ok: false, error: { code: 'storage', message: t('errors.storage.message'), next_step: t('errors.storage.next') } }
    }
  }

  /** There is no demo data to reset: the journeys live in the workflow service. */
  async reset(): Promise<DispatchResult> {
    return { ok: false, error: uiError('not_in_backend') }
  }

  private async check(): Promise<void> {
    if (this.polling) return
    this.polling = true
    try {
      const before = this.revision
      const data = await this.read()
      if (data.meta.revision !== before) this.onChange?.(data)
    } catch (error) {
      console.error('[backend-store] refresh failed', error)
    } finally {
      this.polling = false
    }
  }

  /**
   * The service has no push channel (no websocket, no server-sent events), so the
   * app asks again every few seconds and tells the window only when something changed.
   */
  watch(onChange: (data: WorkflowData) => void): void {
    this.onChange = onChange
    this.poll = setInterval(() => void this.check(), this.pollMs)
  }

  stop(): void {
    if (this.poll) clearInterval(this.poll)
  }
}
