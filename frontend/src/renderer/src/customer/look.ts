// Small shared looks for the customer screens: month names and a picture for each stage.

export const monthFmt = new Intl.DateTimeFormat('en-IN', { month: 'long', year: 'numeric' })

const STAGE_EMOJI: [string, string][] = [
  ['requirement', '📝'],
  ['design', '📐'],
  ['paper', '📄'],
  ['approval', '📄'],
  ['agreement', '🤝'],
  ['foundation', '🏗️'],
  ['structure', '🧱'],
  ['wall', '🧱'],
  ['roof', '🏠'],
  ['finish', '🎨'],
  ['paint', '🎨'],
  ['handover', '🔑'],
  ['loan', '🏦'],
  ['fun', '🎉']
]

/** A small picture for a stage, picked from its id. */
export function stageEmoji(stageId: string): string {
  return STAGE_EMOJI.find(([key]) => stageId.includes(key))?.[1] ?? '🏠'
}
