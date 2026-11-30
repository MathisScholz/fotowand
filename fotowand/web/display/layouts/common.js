export const el = (tag, className) => {
  const element = document.createElement(tag);
  if (className) element.className = className;
  return element;
};

// Erst vollständig dekodieren, dann anzeigen: sonst ruckelt die Animation.
export async function picture(url, className) {
  const image = new Image();
  image.alt = "";
  if (className) image.className = className;
  image.src = url;
  await image.decode();
  return image;
}

export function newTag(parent) {
  const tag = el("div", "tag");
  tag.textContent = "Gerade aufgenommen";
  parent.append(tag);
  return tag;
}

export const finished = (animation) => animation.finished.catch(() => {});
