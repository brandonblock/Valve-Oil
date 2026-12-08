// The orbit projection the 3D charts share (the bed mesh's surface and phase correction's vibration landscape): a point
// in a box normalised to about ±0.5, turned by azimuth and tilted by elevation, with a little perspective.

export type OrbitView = { az: number; el: number; zoom: number }
export type Projected = { sx: number; sy: number; depth: number }

/** A normalised point (xn, yn across, zn up) on a canvas of the given size. */
export function orbitProject(xn: number, yn: number, zn: number, view: OrbitView, width: number, height: number): Projected {
  const a = (view.az * Math.PI) / 180
  const e = (view.el * Math.PI) / 180
  const x1 = xn * Math.cos(a) - yn * Math.sin(a)
  const y1 = xn * Math.sin(a) + yn * Math.cos(a)
  const up = zn * Math.cos(e) + y1 * Math.sin(e)
  const depth = zn * Math.sin(e) - y1 * Math.cos(e)
  // A little perspective, so the box doesn't look inside out.
  const p = 3.2 / (3.2 - depth)
  // Fits the box's bounding sphere, so it stays the same size as it turns, with room for the axis labels.
  const scale = ((Math.min(width, height * 1.3) - 56) / 2 / 0.86) * view.zoom * p
  return { sx: width / 2 + x1 * scale, sy: height / 2 + 6 - up * scale, depth }
}
