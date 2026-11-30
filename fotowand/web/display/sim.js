// Testbilder ohne Server (/display?sim=1). Taste 1: ein Bild, Taste C: "Speicherkarte" mit 12.
const RATIOS = [[3, 2], [3, 2], [3, 2], [2, 3], [2, 3], [4, 5], [16, 9], [1, 1]];
let count = 0;

function testImage() {
  const [a, b] = RATIOS[Math.floor(Math.random() * RATIOS.length)];
  const long = 1500;
  const w = a >= b ? long : Math.round((long * a) / b);
  const h = a >= b ? Math.round((long * b) / a) : long;
  const canvas = Object.assign(document.createElement("canvas"), { width: w, height: h });
  const g = canvas.getContext("2d");
  const hue = Math.random() * 360;
  const gradient = g.createLinearGradient(0, 0, w, h);
  gradient.addColorStop(0, `hsl(${hue},45%,20%)`);
  gradient.addColorStop(1, `hsl(${(hue + 60) % 360},55%,46%)`);
  g.fillStyle = gradient;
  g.fillRect(0, 0, w, h);
  const people = 1 + Math.floor(Math.random() * 5);
  for (let i = 0; i < people; i++) {
    const x = (w * (i + 0.5)) / people, size = h * (0.26 + Math.random() * 0.12);
    g.fillStyle = `hsla(${hue},30%,8%,.93)`;
    g.beginPath();
    g.arc(x, h - size * 1.5, size * 0.27, 0, 7);
    g.fill();
    g.fillRect(x - size * 0.5, h - size * 1.17, size, size * 1.3);
  }
  const number = ++count;
  g.fillStyle = "#fff";
  g.font = `600 ${Math.round(Math.min(w, h) * 0.06)}px "Hanken Grotesk",sans-serif`;
  g.fillText(`Testbild ${number} · ${a}:${b}`, w * 0.05, h * 0.1);
  return new Promise((resolve) => canvas.toBlob((blob) => {
    const url = URL.createObjectURL(blob);
    resolve({ photo: { id: `sim${number}`, w, h }, urls: { gross: url, klein: url, grund: url } });
  }, "image/jpeg", 0.85));
}

export function startSimulator(add) {
  const one = async () => add(await testImage());
  setInterval(one, 8000);
  one();
  document.addEventListener("keydown", async (event) => {
    if (event.key === "1") one();
    if (event.key.toLowerCase() === "c") for (let i = 0; i < 12; i++) await one();
  });
}
