import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { Action, DispatchResult, WorkflowData } from '@shared/types'
import { t } from '@shared/strings'
import { port } from './port'

export interface Toast {
  id: number
  kind: 'ok' | 'error'
  message: string
  detail?: string
}

interface StoreValue {
  data: WorkflowData | null
  loadError: string | null
  /** Sends one action. On failure a message with the next step is shown; nothing fails silently. */
  dispatch(action: Action, success?: string): Promise<DispatchResult>
  reset(): Promise<void>
  toast(message: string, kind?: Toast['kind'], detail?: string): void
  toasts: Toast[]
  dismiss(id: number): void
  now: Date
}

const Ctx = createContext<StoreValue | null>(null)

export function StoreProvider({ children }: { children: ReactNode }): ReactNode {
  const [data, setData] = useState<WorkflowData | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [toasts, setToasts] = useState<Toast[]>([])
  const [now, setNow] = useState(() => new Date())
  const nextId = useRef(1)

  const dismiss = useCallback((id: number) => setToasts((list) => list.filter((x) => x.id !== id)), [])
  const toast = useCallback(
    (message: string, kind: Toast['kind'] = 'ok', detail?: string) => {
      const id = nextId.current++
      setToasts((list) => [...list.slice(-2), { id, kind, message, detail }])
      setTimeout(() => dismiss(id), kind === 'error' ? 6000 : 3000)
    },
    [dismiss]
  )

  const load = useCallback(async () => {
    const result = await port.getData()
    if (result.ok) {
      setData(result.data)
      setLoadError(null)
    } else {
      setLoadError(result.error)
    }
  }, [])

  useEffect(() => {
    void load().then(() => port.dispatch({ type: 'engine.tick' }).then((r) => r.ok && setData(r.data)))
    const off = port.onDataChanged((fresh) => {
      setData(fresh)
      setLoadError(null)
    })
    // keeps "late" and "today" labels right, and lets the engine notice missed deadlines
    const clock = setInterval(() => {
      setNow(new Date())
      void port.dispatch({ type: 'engine.tick' })
    }, 60_000)
    return () => {
      off()
      clearInterval(clock)
    }
  }, [load])

  const dispatch = useCallback(
    async (action: Action, success?: string): Promise<DispatchResult> => {
      const result = await port.dispatch(action)
      if (result.ok) {
        setData(result.data)
        if (success) toast(success)
      } else {
        toast(result.error.message, 'error', result.error.next_step)
      }
      return result
    },
    [toast]
  )

  const reset = useCallback(async () => {
    const result = await port.resetDemo()
    if (result.ok) {
      setData(result.data)
      setLoadError(null)
      toast(t('common.reset_done'))
    } else {
      toast(result.error.message, 'error', result.error.next_step)
    }
  }, [toast])

  const value = useMemo(
    () => ({ data, loadError, dispatch, reset, toast, toasts, dismiss, now }),
    [data, loadError, dispatch, reset, toast, toasts, dismiss, now]
  )
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useStore(): StoreValue {
  const value = useContext(Ctx)
  if (!value) throw new Error('StoreProvider is missing')
  return value
}

/** Remembers who is using this app (no login in the demo). */
export function useSession(key: string): [string | null, (id: string | null) => void] {
  const [id, setId] = useState<string | null>(() => localStorage.getItem(key))
  const set = useCallback(
    (next: string | null) => {
      if (next) localStorage.setItem(key, next)
      else localStorage.removeItem(key)
      setId(next)
    },
    [key]
  )
  return [id, set]
}
