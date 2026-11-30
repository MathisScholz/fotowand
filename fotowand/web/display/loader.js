// Hält die Bilder als Blobs im Speicher: Die Anzeige läuft so auch ohne Verbindung weiter.
const KINDS = ["gross", "klein", "grund"];

export class Loader {
  #photos = new Map();

  urls(id) { return this.#photos.get(id) ?? null; }

  put(id, urls) { this.#photos.set(id, urls); }

  async load(id) {
    if (this.#photos.has(id)) return;
    const blobs = await Promise.all(KINDS.map(async (kind) => {
      const response = await fetch(`/bild/${id}/${kind}`, { signal: AbortSignal.timeout(10000) });
      if (!response.ok) throw new Error(`${id} ${kind}: ${response.status}`);
      return response.blob();
    }));
    this.#photos.set(id, Object.fromEntries(KINDS.map((kind, i) => [kind, URL.createObjectURL(blobs[i])])));
  }

  drop(id) {
    const urls = this.#photos.get(id);
    if (!urls) return;
    this.#photos.delete(id);
    for (const url of new Set(Object.values(urls))) URL.revokeObjectURL(url);
  }
}
