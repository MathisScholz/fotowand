// Flug von der großen Ansicht in eine Rasterzelle, nur mit transform.
// Der Rahmen wird ungleichmäßig skaliert, das Bild darin gegenläufig, damit es unverzerrt deckt.
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);
const mix = (a, b, t) => a + (b - a) * t;

export function flipFrames(from, to, steps = 30) {
  const box = [];
  const img = [];
  for (let i = 0; i <= steps; i++) {
    const t = ease(i / steps);
    const sx = mix(from.w, to.w, t) / from.w;
    const sy = mix(from.h, to.h, t) / from.h;
    const k = Math.max(sx, sy);
    box.push({
      transform: `translate(${mix(from.x, to.x, t) - from.x}px, ${mix(from.y, to.y, t) - from.y}px) scale(${sx}, ${sy})`,
    });
    img.push({ transform: `scale(${k / sx}, ${k / sy})` });
  }
  return { box, img };
}
