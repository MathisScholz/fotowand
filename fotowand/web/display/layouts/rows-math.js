// Wie viele Bilder passen in eine Reihe, und wie breit wird jedes?
export function fitRow(ratios, width, height, gap) {
  const natural = [];
  let used = -gap;
  for (const ratio of ratios) {
    const next = ratio * height;
    // Das Bild nur noch dazunehmen, wenn die Reihe damit näher an die volle Breite kommt
    if (natural.length && used + gap + next - width > width - used) break;
    natural.push(next);
    used += gap + next;
    if (used >= width) break;
  }
  if (!natural.length) return { count: 0, widths: [] };
  const space = width - gap * (natural.length - 1);
  const sum = natural.reduce((a, b) => a + b, 0);
  // Zu wenige Bilder werden nicht gestreckt
  const scale = sum >= space * 0.75 ? space / sum : 1;
  return { count: natural.length, widths: natural.map((w) => w * scale) };
}
