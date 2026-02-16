/**
 * Convert integer FDI to dot notation for display.
 * 35 → "3.5", 17 → "1.7"
 */
export function fdiToDisplay(fdiNumber: number): string {
  const quadrant = Math.floor(fdiNumber / 10);
  const tooth = fdiNumber % 10;
  return `${quadrant}.${tooth}`;
}

/**
 * Convert dot notation to integer FDI.
 * "3.5" → 35, "1.7" → 17
 */
export function fdiToInt(dotNotation: string): number {
  if (dotNotation.includes(".")) {
    const [q, t] = dotNotation.split(".");
    return parseInt(q) * 10 + parseInt(t);
  }
  return parseInt(dotNotation);
}
