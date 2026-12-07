// Speech-to-text, fully offline. The UI records the voice, this file saves the
// recording and runs whisper.cpp (`whisper-cli`) on it. Nothing leaves the PC.
//
// Tamil speech is translated to English text by the model, so the same simple
// word matching works for both languages.
import { execFile } from 'node:child_process'
import { existsSync, promises as fs, readdirSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import type { Language, VoiceResult, VoiceStatus } from '@shared/types'
import { t } from '@shared/strings'

const CLI_NAME = 'whisper-cli'
const EXTRA_BIN_DIRS = ['/home/linuxbrew/.linuxbrew/bin', '/opt/homebrew/bin', '/usr/local/bin', '/usr/bin']
const MAX_WAV_BYTES = 2 * 1024 * 1024 // a little over one minute of 16 kHz mono

function findCli(): string | null {
  const fromEnv = process.env.INIHOME_WHISPER_CLI
  if (fromEnv && existsSync(fromEnv)) return fromEnv
  const dirs = [...(process.env.PATH ?? '').split(path.delimiter), ...EXTRA_BIN_DIRS].filter(Boolean)
  for (const dir of dirs) {
    const full = path.join(dir, CLI_NAME)
    if (existsSync(full)) return full
  }
  return null
}

function findModel(dirs: string[]): string | null {
  const fromEnv = process.env.INIHOME_WHISPER_MODEL
  if (fromEnv && existsSync(fromEnv)) return fromEnv
  for (const dir of dirs) {
    try {
      const models = readdirSync(dir).filter((f) => /^ggml-.*\.bin$/.test(f)).sort()
      const best = models.find((f) => f.includes('small')) ?? models[0]
      if (best) return path.join(dir, best)
    } catch {
      /* no such folder */
    }
  }
  return null
}

function error(code: string, saved: string | null): VoiceResult {
  return { ok: false, path: saved, error: { code, message: t(`errors.${code}.message`), next_step: t(`errors.${code}.next`) } }
}

export class Voice {
  private readonly cli: string | null
  private readonly model: string | null
  private readonly attachmentsDir: string

  constructor(modelDirs: string[], attachmentsDir: string) {
    this.cli = findCli()
    this.model = findModel(modelDirs)
    this.attachmentsDir = attachmentsDir
  }

  status(): VoiceStatus {
    if (this.cli && this.model) return { ready: true, message: '', next_step: '' }
    return { ready: false, message: t('errors.voice_not_set_up.message'), next_step: t('errors.voice_not_set_up.next') }
  }

  /** Saves the recording, then turns it into English text. The recording is kept even when this fails. */
  async transcribe(wav: ArrayBuffer, language: Language): Promise<VoiceResult> {
    const bytes = Buffer.from(wav)
    if (bytes.length < 44 || bytes.toString('ascii', 0, 4) !== 'RIFF' || bytes.toString('ascii', 8, 12) !== 'WAVE') return error('voice_failed', null)
    if (bytes.length > MAX_WAV_BYTES) return error('voice_too_long', null)

    await fs.mkdir(this.attachmentsDir, { recursive: true })
    const name = `voice_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}.wav`
    const full = path.join(this.attachmentsDir, name)
    await fs.writeFile(full, bytes)
    const saved = `attachments/${name}`

    if (!this.cli || !this.model) return error('voice_not_set_up', saved)
    const threads = String(Math.max(2, Math.min(8, os.cpus().length - 2)))
    const args = ['-m', this.model, '-l', language === 'ta' ? 'ta' : 'en', ...(language === 'ta' ? ['-tr'] : []), '-t', threads, '-np', '-nt', '--prompt', t('voice.model_hint'), '-f', full]
    try {
      const out = await new Promise<string>((resolve, reject) => {
        execFile(this.cli!, args, { timeout: 90_000, maxBuffer: 1024 * 1024 }, (err, stdout) => (err ? reject(err) : resolve(stdout)))
      })
      // the model marks silence and noise in brackets, for example [BLANK_AUDIO] or (music)
      const text = out.replace(/\[[^\]]*\]|\([^)]*\)/g, ' ').replace(/\s+/g, ' ').trim()
      if (!text) return error('voice_empty', saved)
      return { ok: true, text, path: saved }
    } catch (e) {
      console.error('[voice] whisper failed', e)
      return error('voice_failed', saved)
    }
  }
}
