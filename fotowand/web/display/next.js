// "Als Nächstes" aus der Regie: Der Stand wird ständig wiederholt, gehandelt wird nur bei einem neuen Wunsch.
const TOO_OLD_SECONDS = 60;
const KEPT = 5; // so viele gewünschte Fotos bleiben geladen, auch wenn sie alt sind

export function createNextTracker() {
  let seen = null; // null: noch kein Stand erhalten
  let kept = [];
  return {
    kept: () => [...kept],
    check(wish) {
      const first = seen === null;
      if (!wish) {
        if (first) seen = 0;
        return null;
      }
      const isNew = wish.nr > (seen ?? 0);
      seen = Math.max(seen ?? 0, wish.nr);
      // Was schon vor dem Öffnen der Anzeige gewünscht war, ist erledigt
      if (first || !isNew || wish.alter > TOO_OLD_SECONDS) return null;
      kept = [...kept.filter((id) => id !== wish.id), wish.id].slice(-KEPT);
      return wish;
    },
  };
}
