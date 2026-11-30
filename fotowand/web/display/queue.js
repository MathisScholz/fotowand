// Welches Foto kommt als nächstes? Neue haben Vorrang, alte kommen gewichtet zufällig dran.
export class Queue {
  #photos = new Map();
  #pending = [];
  #recent = [];
  #maxBig;
  #added = 0;
  #random;

  constructor({ maxBig = 12, random = Math.random } = {}) {
    this.#maxBig = maxBig;
    this.#random = random;
  }

  set maxBig(value) {
    this.#maxBig = value;
    this.#trim();
  }

  get size() { return this.#photos.size; }
  get waiting() { return this.#pending.length; }
  has(id) { return this.#photos.has(id); }
  get(id) { return this.#photos.get(id) ?? null; }
  all() { return [...this.#photos.values()]; }

  #trim() {
    // Bei einer ganzen Karte wandern die ältesten direkt in den Bestand
    // Ausdrücklich gewünschte bleiben immer
    const wished = (id) => this.get(id)?.requested;
    while (this.#pending.filter((id) => !wished(id)).length > this.#maxBig) {
      this.#pending.splice(this.#pending.findIndex((id) => !wished(id)), 1);
    }
  }

  // Wunsch aus der Regie: kommt als Nächstes dran
  promote(id) {
    const photo = this.get(id);
    if (!photo) return;
    photo.requested = true;
    this.#pending = [id, ...this.#pending.filter((other) => other !== id)];
  }

  add(photo, isNew, now) {
    if (this.has(photo.id)) return;
    this.#photos.set(photo.id, { ...photo, last: 0, requested: false, seq: ++this.#added });
    if (isNew) this.#pending.push(photo.id);
    this.#trim();
  }

  remove(id) {
    this.#photos.delete(id);
    this.#pending = this.#pending.filter((other) => other !== id);
    this.#recent = this.#recent.filter((other) => other !== id);
  }

  nextNew() {
    if (!this.#pending.length) return null;
    const photo = this.get(this.#pending.shift());
    const result = { ...photo };
    photo.requested = false;
    return result;
  }

  // Von nextNew() geholt, aber doch nicht gezeigt: zurück an den Anfang
  requeue(photo) {
    const stored = this.get(photo.id);
    if (!stored) return;
    stored.requested = !!photo.requested;
    this.#pending = [photo.id, ...this.#pending.filter((other) => other !== photo.id)];
  }

  // Diashow: das nächste Foto nach der laufenden Nummer, am Ende wieder von vorn
  after(seq) {
    const settled = this.all().filter((p) => !this.#pending.includes(p.id));
    const list = settled.length ? settled : this.all();
    return list.find((p) => p.seq > seq) ?? list[0] ?? null;
  }

  pickOld(exclude = [], now = 0) {
    const all = this.all();
    const allowed = all.filter((p) => !exclude.includes(p.id));
    const rested = allowed.filter((p) => !this.#recent.includes(p.id) && !this.#pending.includes(p.id));
    const candidates = rested.length ? rested : allowed.length ? allowed : all;
    if (!candidates.length) return null;
    const weights = candidates.map((p) => (now - p.last) / 1000 + 3);
    let rest = this.#random() * weights.reduce((sum, w) => sum + w, 0);
    return candidates.find((_, i) => (rest -= weights[i]) <= 0) ?? candidates.at(-1);
  }

  mark(id, now) {
    const photo = this.get(id);
    if (!photo) return;
    photo.last = now;
    this.#recent.push(id);
    while (this.#recent.length > Math.min(6, Math.floor(this.size / 2))) this.#recent.shift();
  }
}
