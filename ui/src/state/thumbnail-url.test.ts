import { describe, expect, it, vi } from 'vitest'

vi.mock('./printer', () => ({
  client: { fileUrl: (root: string, path: string) => `/server/files/${root}/${path}` },
  afterKlipperAnswers: () => null,
  useConnected: () => false,
  useFilesRev: () => 0,
  usePrinter: () => 0,
}))
import { thumbnailUrl, type FileMeta } from './files'

const meta = (relative_path: string) => ({ thumbnails: [{ width: 300, height: 300, size: 1, relative_path }] }) as FileMeta

describe('thumbnailUrl', () => {
  it("takes a G-code file's thumbnail from its own folder", () => {
    expect(thumbnailUrl('USB/part.gcode', meta('.thumbs/part-300x300.png')))
      .toBe('/server/files/gcodes/USB/.thumbs/part-300x300.png')
    expect(thumbnailUrl('part.gcode', meta('.thumbs/part-300x300.png')))
      .toBe('/server/files/gcodes/.thumbs/part-300x300.png')
  })

  it("takes a .3mf's thumbnail from the G-code folder, as QIDI's Moonraker gives it (issue #547)", () => {
    expect(thumbnailUrl('USB/part.gcode.3mf', meta('.thumbs/USB/part.gcode/plate_1.png')))
      .toBe('/server/files/gcodes/.thumbs/USB/part.gcode/plate_1.png')
    expect(thumbnailUrl('part.gcode.3mf', meta('.thumbs/part.gcode/plate_1.png')))
      .toBe('/server/files/gcodes/.thumbs/part.gcode/plate_1.png')
  })
})
