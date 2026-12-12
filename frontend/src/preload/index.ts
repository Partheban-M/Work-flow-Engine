// The whole API the UI can reach. One function per message; the UI never sees
// ipcRenderer, the file system or Node.
import { contextBridge, ipcRenderer } from 'electron'
import type { Action, DataPort, Language, WorkflowData } from '@shared/types'

const kindArg = process.argv.find((a) => a.startsWith('--inihome-app='))
const appKind = kindArg?.endsWith('partner') ? 'partner' : 'customer'

const api: DataPort & { showDataFile(): Promise<void> } = {
  appKind,
  getData: () => ipcRenderer.invoke('data:get'),
  dispatch: (action: Action) => ipcRenderer.invoke('data:dispatch', action),
  onDataChanged: (cb: (data: WorkflowData) => void) => {
    const listener = (_event: unknown, data: WorkflowData): void => cb(data)
    ipcRenderer.on('data:changed', listener)
    return () => {
      ipcRenderer.removeListener('data:changed', listener)
    }
  },
  resetDemo: () => ipcRenderer.invoke('data:reset'),
  pickPhoto: () => ipcRenderer.invoke('photo:pick'),
  readPhoto: (path: string) => ipcRenderer.invoke('photo:read', path),
  pickDocument: () => ipcRenderer.invoke('file:pick'),
  openFile: (path: string) => ipcRenderer.invoke('file:open', path),
  info: () => ipcRenderer.invoke('app:info'),
  getLibrary: () => ipcRenderer.invoke('library:get'),
  voiceStatus: () => ipcRenderer.invoke('voice:status'),
  transcribe: (wav: ArrayBuffer, language: Language) => ipcRenderer.invoke('voice:transcribe', wav, language),
  showDataFile: () => ipcRenderer.invoke('app:show-data-file')
}

contextBridge.exposeInMainWorld('inihome', api)
