import { app, BrowserWindow, dialog, ipcMain, session, shell, type IpcMainInvokeEvent } from 'electron'
import { spawn } from 'node:child_process'
import { promises as fs, readFileSync } from 'node:fs'
import path from 'node:path'
import type { Action, AppKind, Language, LibraryItem } from '@shared/types'
import { buildSampleLibrary } from '@shared/library'
import { Store } from './store'
import { Voice } from './voice'

// ---- which app is this? -------------------------------------------------
// Packaged: the builder writes "inihomeApp" into package.json.
// Development: INIHOME_APP, default customer. `npm run dev` starts the
// customer app, which then starts the partner app as a second process.
function readPackagedKind(): AppKind | null {
  try {
    const pkg = JSON.parse(readFileSync(path.join(app.getAppPath(), 'package.json'), 'utf8'))
    return pkg.inihomeApp === 'partner' || pkg.inihomeApp === 'customer' ? pkg.inihomeApp : null
  } catch {
    return null
  }
}
const envKind = process.env.INIHOME_APP === 'partner' ? 'partner' : process.env.INIHOME_APP === 'customer' ? 'customer' : null
const APP_KIND: AppKind = (app.isPackaged ? readPackagedKind() : null) ?? envKind ?? 'customer'
const DEV_URL = !app.isPackaged ? process.env.ELECTRON_RENDERER_URL : undefined

// Each app keeps its own browser profile so the two can run side by side.
app.setName(APP_KIND === 'customer' ? 'INIHOME Customer' : 'INIHOME Partner')
app.setPath('userData', path.join(app.getPath('appData'), `inihome-workflow-demo-${APP_KIND}`))

// ---- where is the data file? ---------------------------------------------
// 1. INIHOME_DATA_DIR if set
// 2. development: <repo>/data
// 3. packaged AppImage: a "data" folder next to the AppImage file
// 4. otherwise ~/.local/share/inihome-workflow-demo/data
function dataDir(): string {
  if (process.env.INIHOME_DATA_DIR) return path.resolve(process.env.INIHOME_DATA_DIR)
  if (!app.isPackaged) return path.join(app.getAppPath(), 'data')
  if (process.env.APPIMAGE) return path.join(path.dirname(process.env.APPIMAGE), 'data')
  return path.join(app.getPath('appData'), 'inihome-workflow-demo', 'data')
}

const store = new Store(dataDir(), APP_KIND)
let win: BrowserWindow | null = null

// Speech model: a "models" folder next to the data folder, inside it, or in the project.
const voice = new Voice(
  [path.join(store.dir, '..', 'models'), path.join(store.dir, 'models'), path.join(store.dir, '..', '..', 'models'), path.join(app.getAppPath(), 'models')],
  store.attachmentsDir
)

// ---- the big sample product library ---------------------------------------
// Kept outside the workflow file: it is read-only and has thousands of rows.
const libraryFile = path.join(store.dir, 'product_library.json')
let libraryCache: { mtime: number; items: LibraryItem[] } | null = null
async function readLibrary(): Promise<LibraryItem[]> {
  try {
    const stat = await fs.stat(libraryFile)
    if (libraryCache && libraryCache.mtime === stat.mtimeMs) return libraryCache.items
    const items = JSON.parse(await fs.readFile(libraryFile, 'utf8')) as LibraryItem[]
    if (!Array.isArray(items)) throw new Error('not a list')
    libraryCache = { mtime: stat.mtimeMs, items }
    return items
  } catch {
    const items = buildSampleLibrary()
    try {
      await fs.mkdir(store.dir, { recursive: true })
      const tmp = `${libraryFile}.${process.pid}.tmp`
      await fs.writeFile(tmp, JSON.stringify(items))
      await fs.rename(tmp, libraryFile)
    } catch (error) {
      console.error('[library] could not write the sample library', error)
    }
    return items
  }
}

function pageUrl(): { url?: string; file?: string } {
  const page = `${APP_KIND}.html`
  if (DEV_URL) return { url: `${DEV_URL}/${page}` }
  return { file: path.join(__dirname, '../renderer', page) }
}

function createWindow(): void {
  const customer = APP_KIND === 'customer'
  win = new BrowserWindow({
    width: customer ? 430 : 480,
    height: 860,
    x: customer ? 60 : 540,
    y: 40,
    minWidth: 340,
    minHeight: 520,
    title: app.getName(),
    backgroundColor: '#EEF1F6',
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, '../preload/index.cjs'),
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
      // both windows stay live during a side-by-side demo, even when one is behind the other
      backgroundThrottling: false,
      additionalArguments: [`--inihome-app=${APP_KIND}`]
    }
  })
  win.once('ready-to-show', () => win?.show())
  // The UI never opens other pages or windows.
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  win.webContents.on('will-navigate', (event, url) => {
    if (!DEV_URL || !url.startsWith(DEV_URL)) event.preventDefault()
  })
  const target = pageUrl()
  if (target.url) void win.loadURL(target.url)
  else void win.loadFile(target.file!)
  win.on('closed', () => {
    win = null
  })
}

/** Only our own window may call the API. */
function trusted(event: IpcMainInvokeEvent): boolean {
  if (!win || event.sender.id !== win.webContents.id) return false
  const frame = event.senderFrame
  return !!frame && frame.routingId === win.webContents.mainFrame.routingId
}

function insideAttachments(relative: string): string | null {
  const full = path.resolve(store.dir, relative)
  return full.startsWith(store.attachmentsDir + path.sep) ? full : null
}

function registerApi(): void {
  ipcMain.handle('data:get', async (event) => {
    if (!trusted(event)) return { ok: false, error: 'not allowed' }
    try {
      return { ok: true, data: await store.read() }
    } catch (error) {
      return { ok: false, error: error instanceof Error ? error.message : String(error) }
    }
  })

  ipcMain.handle('data:dispatch', async (event, action: Action) => {
    if (!trusted(event) || !action || typeof action !== 'object' || typeof action.type !== 'string') {
      return { ok: false, error: { code: 'unknown_action', message: 'Not allowed.', next_step: 'Restart the app.' } }
    }
    return store.dispatch(action)
  })

  ipcMain.handle('data:reset', async (event) => {
    if (!trusted(event)) return { ok: false, error: { code: 'storage', message: 'Not allowed.', next_step: 'Restart the app.' } }
    return store.reset()
  })

  // Copies a chosen photo into data/attachments and returns its path inside data/.
  ipcMain.handle('photo:pick', async (event) => {
    if (!trusted(event) || !win) return null
    const picked = await dialog.showOpenDialog(win, {
      properties: ['openFile'],
      filters: [{ name: 'Photos', extensions: ['jpg', 'jpeg', 'png', 'webp'] }]
    })
    if (picked.canceled || picked.filePaths.length === 0) return null
    const source = picked.filePaths[0]
    const stat = await fs.stat(source)
    if (stat.size > 15 * 1024 * 1024) return null
    const name = `${Date.now().toString(36)}${path.extname(source).toLowerCase()}`
    await fs.mkdir(store.attachmentsDir, { recursive: true })
    await fs.copyFile(source, path.join(store.attachmentsDir, name))
    return `attachments/${name}`
  })

  ipcMain.handle('photo:read', async (event, relative: string) => {
    if (!trusted(event) || typeof relative !== 'string') return null
    const full = insideAttachments(relative)
    if (!full) return null
    try {
      const ext = path.extname(full).slice(1).replace('jpg', 'jpeg')
      const mime = ext === 'wav' ? 'audio/wav' : `image/${ext}`
      return `data:${mime};base64,${(await fs.readFile(full)).toString('base64')}`
    } catch {
      return null
    }
  })

  // Copies a chosen paper into data/attachments. Returns its path inside data/ and its original name.
  ipcMain.handle('file:pick', async (event) => {
    if (!trusted(event) || !win) return null
    const picked = await dialog.showOpenDialog(win, {
      properties: ['openFile'],
      filters: [{ name: 'Papers', extensions: ['pdf', 'jpg', 'jpeg', 'png', 'webp', 'doc', 'docx', 'xls', 'xlsx'] }]
    })
    if (picked.canceled || picked.filePaths.length === 0) return null
    const source = picked.filePaths[0]
    const stat = await fs.stat(source)
    if (stat.size > 25 * 1024 * 1024) return null
    const name = `${Date.now().toString(36)}${path.extname(source).toLowerCase()}`
    await fs.mkdir(store.attachmentsDir, { recursive: true })
    await fs.copyFile(source, path.join(store.attachmentsDir, name))
    return { path: `attachments/${name}`, name: path.basename(source) }
  })

  // Opens an attached file with the computer's own app. Only files inside data/attachments.
  ipcMain.handle('file:open', async (event, relative: string) => {
    if (!trusted(event) || typeof relative !== 'string') return false
    const full = insideAttachments(relative)
    if (!full) return false
    return (await shell.openPath(full)) === ''
  })

  ipcMain.handle('library:get', async (event) => (trusted(event) ? readLibrary() : []))

  ipcMain.handle('voice:status', (event) => (trusted(event) ? voice.status() : { ready: false, message: '', next_step: '' }))

  ipcMain.handle('voice:transcribe', async (event, wav: ArrayBuffer, language: Language) => {
    if (!trusted(event) || !(wav instanceof ArrayBuffer)) {
      return { ok: false, path: null, error: { code: 'voice_failed', message: 'Not allowed.', next_step: 'Restart the app.' } }
    }
    return voice.transcribe(wav, language === 'ta' ? 'ta' : 'en')
  })

  ipcMain.handle('app:info', (event) => (trusted(event) ? { dataPath: store.file } : { dataPath: '' }))

  ipcMain.handle('app:show-data-file', (event) => {
    if (trusted(event)) shell.showItemInFolder(store.file)
  })
}

/** In development one command starts both apps: the customer app launches the partner app. */
function startPartnerInDev(): void {
  if (app.isPackaged || APP_KIND !== 'customer' || process.env.INIHOME_SOLO || envKind === 'customer') return
  const child = spawn(process.execPath, process.argv.slice(1), {
    env: { ...process.env, INIHOME_APP: 'partner' },
    stdio: 'inherit'
  })
  app.on('before-quit', () => child.kill())
}

app.on('window-all-closed', () => app.quit())

void app.whenReady().then(async () => {
  try {
    await store.init()
  } catch (error) {
    dialog.showErrorBox('INIHOME', `The data folder could not be prepared:\n${store.dir}\n\n${String(error)}`)
  }
  // The only permission the UI gets is the microphone, for voice input. No camera, no screen.
  session.defaultSession.setPermissionRequestHandler((webContents, permission, callback, details) => {
    const types = (details as { mediaTypes?: string[] }).mediaTypes ?? []
    const ours = !!win && webContents.id === win.webContents.id
    callback(ours && permission === 'media' && types.length > 0 && types.every((x) => x === 'audio'))
  })
  session.defaultSession.setPermissionCheckHandler((webContents, permission, _origin, details) => {
    const ours = !!win && !!webContents && webContents.id === win.webContents.id
    return ours && permission === 'media' && (details.mediaType === 'audio' || details.mediaType === 'unknown')
  })
  registerApi()
  createWindow()
  store.watch((data) => win?.webContents.send('data:changed', data))
  startPartnerInDev()
})

app.on('will-quit', () => store.stop())
