import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '../styles.css'
import { StoreProvider } from '../store'
import { App } from './App'
import { Safe } from '@ui/kit'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Safe>
      <StoreProvider>
        <App />
      </StoreProvider>
    </Safe>
  </StrictMode>
)
