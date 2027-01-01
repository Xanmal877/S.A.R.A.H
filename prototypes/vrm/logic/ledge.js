// Adapted from Uvi's ledge.ts exposed/inspectSeat geometry (see LICENSE-Uvi.txt).
export function ledgeContact(ledge, offset, halfWidth) {
  if (!ledge || ![ledge.x, ledge.y, ledge.z, ledge.width, offset, halfWidth].every(Number.isFinite) ||
      halfWidth <= 0 || ledge.width < 2 * halfWidth) return null;
  const within = Math.min(Math.max(offset, halfWidth), ledge.width - halfWidth);
  return { x: ledge.x + within, y: ledge.y, z: ledge.z };
}
