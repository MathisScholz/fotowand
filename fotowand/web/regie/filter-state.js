// Merkt sich die gewählten Werte genau: Unberührte werden nicht auf Reglerschritte gerundet.
export function createSliderState(initial) {
  let chosen = { ...initial };
  let dirty = false;
  return {
    get dirty() { return dirty; },
    values: () => ({ ...chosen }),
    change(key, value) {
      chosen[key] = value;
      dirty = true;
    },
    replace(next) {
      chosen = { ...next };
      dirty = true;
    },
  };
}
