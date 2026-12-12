// Im Rückblick wandert das Foto-Fenster ständig weiter. Ein Foto, das herausrutscht, soll nicht mitten im Bild
// verschwinden, sondern noch eine Weile im Umlauf bleiben und erst dann vergessen werden.
export function createLeaving(ms = 10 * 60 * 1000, now = () => performance.now()) {
  const since = new Map();
  return {
    // Welche der bekannten Fotos jetzt vergessen werden sollen.
    expired(known, wanted, grace) {
      const gone = [];
      for (const id of known) {
        if (wanted.has(id)) {
          since.delete(id);
          continue;
        }
        const start = since.get(id) ?? now();
        since.set(id, start);
        if (!grace || now() - start >= ms) {
          gone.push(id);
          since.delete(id);
        }
      }
      return gone;
    },
  };
}
