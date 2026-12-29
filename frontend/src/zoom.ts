// At fit, a large connected component can shrink a 200 × 86 card to a few
// pixels. Aim for 240 CSS pixels, keeping the card clear of the zoom bar.
export function connectionZoom(
  width: number,
  height: number,
  controls: number,
  layout: { w: number; h: number },
) {
  const fit = Math.min(width / layout.w, height / layout.h);
  if (!(fit > 0)) return 1;
  const available = Math.min(
    (width - 40) / 200,
    (height - 2 * controls - 28) / 86,
  );
  const desired = Math.max(1.3 * fit, 240 / 200);
  return Math.max(1, Math.min(desired, available) / fit);
}

export function wheelFactor(delta: number, mode: number, page: number) {
  const pixels = delta * (mode === 1 ? 16 : mode === 2 ? page : 1);
  return 1.3 ** Math.max(-1, Math.min(1, -pixels / 100));
}

// Split the new origin between positive padding and whole-pixel scroll.
// Trailing space keeps the browser from clamping scroll when zooming out.
export function zoomAxis(
  size: number,
  origin: number,
  cursor: number | undefined,
  ratio: number,
  zoom: number,
) {
  // Buttons use the fixed canvas bounds, independent of scrollbar visibility.
  const anchor = cursor ?? size / 2;
  return positionAxis(size, anchor - (anchor - origin) * ratio, zoom);
}

export function panAxis(
  size: number,
  origin: number,
  delta: number,
  zoom: number,
) {
  // Keep a strip of the diagram reachable, even after dragging past the edge.
  const visible = Math.min(48, (size * zoom) / 2);
  const next = Math.max(
    visible - size * zoom,
    Math.min(size - visible, origin + delta),
  );
  return positionAxis(size, next, zoom);
}

export function positionAxis(size: number, next: number, zoom: number) {
  const scroll = Math.max(0, Math.ceil(-next));
  return {
    scroll,
    before: next + scroll,
    after: Math.max(0, size * (1 - zoom) - next),
  };
}
