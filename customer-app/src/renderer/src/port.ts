// The UI talks to data only through this port. Today it is the Electron
// preload API; a web or mobile build can supply the same interface over HTTP.
import type { DataPort } from '@shared/types'

declare global {
  interface Window {
    inihome: DataPort & { showDataFile(): Promise<void> }
  }
}

export const port = window.inihome
