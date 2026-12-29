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
