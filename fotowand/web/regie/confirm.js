// Heikle Aktionen brauchen einen zweiten Tipp, damit nichts versehentlich passiert.
const CONFIRM_MS = 3000;

// Die Beschriftung darf eine Funktion sein; mit dem Rückgabewert wird sie aufgefrischt.
export function confirmTwice(element, label, action) {
  let armed = null;
  const text = () => (typeof label === "function" ? label() : label);
  const reset = () => {
    clearTimeout(armed);
    armed = null;
    element.textContent = text();
    element.removeAttribute("aria-pressed");
  };
  element.textContent = text();
  element.addEventListener("click", () => {
    if (armed !== null) {
      reset();
      action();
      return;
    }
    element.textContent = "Wirklich?";
    element.setAttribute("aria-pressed", "true");
    armed = setTimeout(reset, CONFIRM_MS);
  });
  return () => {
    if (armed === null) element.textContent = text();
  };
}
