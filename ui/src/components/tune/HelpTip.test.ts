import { describe, expect, it } from 'vitest'
import { en } from '../../i18n/en'
import { HELP_TOPICS, helpPlace } from './HelpTip'
import { MOTION_TOOLS } from './motion/motion-tools'

describe('Tune help', () => {
  it('has a title, what it does and how to use it for every topic', () => {
    for (const topic of HELP_TOPICS) {
      const entry = (en.tune.help as Record<string, unknown>)[topic] as Record<string, string>
      expect(entry, topic).toBeDefined()
      for (const part of ['title', 'what', 'use']) expect(entry[part], `${topic}.${part}`).toMatch(/\S/)
    }
  })
  it('covers every Motion tool', () => {
    for (const tool of MOTION_TOOLS) expect(HELP_TOPICS as readonly string[]).toContain(tool)
  })
})

describe('helpPlace', () => {
  it('opens under the button', () => expect(helpPlace({ left: 100, bottom: 50 }, 1600)).toEqual({ top: 56, left: 100, width: 320 }))
  it('moves left to stay on a narrow screen', () => expect(helpPlace({ left: 170, bottom: 50 }, 390)).toEqual({ top: 56, left: 58, width: 320 }))
  it('narrows on a very small screen', () => expect(helpPlace({ left: 10, bottom: 0 }, 300)).toEqual({ top: 6, left: 12, width: 276 }))
})
