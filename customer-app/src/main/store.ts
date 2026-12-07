// The only code that touches data/workflow_data.json.
//
// Safe writes: every change takes a lock file, re-reads the newest JSON,
// applies the change, writes a temp file, flushes it to disk and renames it
// over the real file. A rename is atomic, so a reader never sees half a file,
// and the lock means two apps saving at once cannot lose each other's change.
import { promises as fs, watch, type FSWatcher } from 'node:fs'
import path from 'node:path'
import type { Action, DispatchResult, WorkflowData } from '@shared/types'
import { buildSeed, checkShape } from '@shared/seed'
import { FILE_VERSION } from '@shared/types'
import { applyAction } from '@shared/engine/actions'
import { EngineError } from '@shared/engine/util'
import { t } from '@shared/strings'

const FILE_NAME = 'workflow_data.json'
const LOCK_WAIT_MS = 4000
const LOCK_STALE_MS = 8000

const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms))

export class Store {
  readonly dir: string
  readonly file: string
  private readonly lock: string
  private readonly appKind: string
  private watcher: FSWatcher | null = null
  private poll: NodeJS.Timeout | null = null
  private lastRevision = -1
  private lastMtime = 0
  private debounce: NodeJS.Timeout | null = null

  constructor(dir: string, appKind: string) {
    this.dir = dir
    this.file = path.join(dir, FILE_NAME)
    this.lock = `${this.file}.lock`
    this.appKind = appKind
  }

  get attachmentsDir(): string {
    return path.join(this.dir, 'attachments')
  }

  /** Creates the folder and the first data file if they are missing. */
  async init(): Promise<void> {
    await fs.mkdir(this.attachmentsDir, { recursive: true })
    await this.withLock(() => this.setAsideOldVersion())
    try {
      await fs.access(this.file)
    } catch {
      await this.withLock(async () => {
        try {
          await fs.access(this.file)
        } catch {
          await this.write(buildSeed())
        }
      })
    }
  }

  /** A file from an older version of the demo is kept as a backup, and fresh demo data takes its place. */
  private async setAsideOldVersion(): Promise<void> {
    try {
      const parsed = JSON.parse(await fs.readFile(this.file, 'utf8')) as { file_version?: unknown }
      if (parsed.file_version === FILE_VERSION) return
      const backup = path.join(this.dir, `workflow_data.v${String(parsed.file_version ?? 'old')}.backup.json`)
      await fs.rename(this.file, backup)
      console.warn(`[store] older data file kept as ${backup}`)
    } catch {
      /* no file yet, or unreadable: read() reports a damaged file with a next step */
    }
  }

  async read(): Promise<WorkflowData> {
    let lastError: unknown
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        const parsed: unknown = JSON.parse(await fs.readFile(this.file, 'utf8'))
        const problem = checkShape(parsed)
        if (problem) throw new Error(problem)
        return parsed as WorkflowData
      } catch (error) {
        lastError = error
        await sleep(40)
      }
    }
    throw new Error(`${this.file}: ${lastError instanceof Error ? lastError.message : String(lastError)}`)
  }

  private async write(data: WorkflowData): Promise<void> {
    data.meta = {
      revision: (data.meta?.revision ?? 0) + 1,
      updated_at: new Date().toISOString(),
      updated_by: this.appKind
    }
    // file_version stays the first key
    const { file_version, meta, ...rest } = data
    const body = JSON.stringify({ file_version, meta, ...rest }, null, 2) + '\n'
    const tmp = `${this.file}.${process.pid}.tmp`
    const handle = await fs.open(tmp, 'w')
    try {
      await handle.writeFile(body, 'utf8')
      await handle.sync()
    } finally {
      await handle.close()
    }
    await fs.rename(tmp, this.file)
    this.lastRevision = data.meta.revision
  }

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

  /** Read newest file, apply one action, save. Errors come back with a next step. */
  async dispatch(action: Action): Promise<DispatchResult> {
    try {
      return await this.withLock(async () => {
        const data = await this.read()
        const before = JSON.stringify(data)
        const outcome = applyAction(data, action, { now: new Date().toISOString() })
        if (JSON.stringify(data) !== before) await this.write(data)
        return { ok: true as const, data, created_id: outcome.created_id }
      })
    } catch (error) {
      if (error instanceof EngineError) {
        return { ok: false, error: { code: error.code, message: error.message, next_step: error.next_step } }
      }
      console.error('[store] dispatch failed', error)
      return { ok: false, error: { code: 'storage', message: t('errors.storage.message'), next_step: t('errors.storage.next') } }
    }
  }

  async reset(): Promise<DispatchResult> {
    try {
      return await this.withLock(async () => {
        let revision = 0
        try {
          revision = (await this.read()).meta.revision
        } catch {
          /* damaged file: reset replaces it */
        }
        const data = buildSeed()
        data.meta.revision = revision
        await this.write(data)
        return { ok: true as const, data }
      })
    } catch (error) {
      console.error('[store] reset failed', error)
      return { ok: false, error: { code: 'storage', message: t('errors.storage.message'), next_step: t('errors.storage.next') } }
    }
  }

  /** Calls back whenever the file changes, whoever changed it. */
  watch(onChange: (data: WorkflowData) => void): void {
    const check = async (): Promise<void> => {
      try {
        const stat = await fs.stat(this.file)
        if (stat.mtimeMs === this.lastMtime) return
        this.lastMtime = stat.mtimeMs
        const data = await this.read()
        if (data.meta.revision === this.lastRevision) return
        this.lastRevision = data.meta.revision
        onChange(data)
      } catch {
        /* file is being replaced; the next tick picks it up */
      }
    }
    const soon = (): void => {
      if (this.debounce) clearTimeout(this.debounce)
      this.debounce = setTimeout(() => void check(), 60)
    }
    try {
      // watch the folder: the file itself is replaced on every save
      this.watcher = watch(this.dir, (_event, name) => {
        if (!name || name === FILE_NAME) soon()
      })
      this.watcher.on('error', () => undefined)
    } catch {
      /* polling below still works */
    }
    this.poll = setInterval(() => void check(), 1000)
  }

  stop(): void {
    this.watcher?.close()
    if (this.poll) clearInterval(this.poll)
    if (this.debounce) clearTimeout(this.debounce)
  }
}
