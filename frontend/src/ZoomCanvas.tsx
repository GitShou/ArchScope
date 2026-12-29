import {
  useLayoutEffect,
  useState,
  useRef,
  type ReactNode,
  type PointerEvent,
} from "react";
import type { Layout } from "./layout";
import { panAxis, wheelFactor, zoomAxis } from "./zoom";

type Camera = { zoom: number; x: number; y: number; restored?: boolean };
export function captureCamera() {
  const el = document.querySelector<HTMLElement>(".canvas");
  const svg = el?.querySelector("svg");
  if (!el || !svg) return;
  const f = el.getBoundingClientRect(),
    s = svg.getBoundingClientRect();
  if (!s.width || !s.height) return;
  return {
    zoom: Number(el.style.getPropertyValue("--zoom") || 1),
    x: (f.left + f.width / 2 - s.left) / s.width,
    y: (f.top + f.height / 2 - s.top) / s.height,
  };
}
export function ZoomCanvas({
  children,
  layout,
  selected,
  camera,
  allHidden,
  onBackgroundClick,
}: {
  children: ReactNode;
  layout: Layout;
  selected: string;
  camera?: Camera;
  allHidden?: boolean;
  onBackgroundClick?: () => void;
}) {
  const diagram = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLDivElement>(null);
  const zoom = useRef(1);
  const [showMap, toggleMap] = useState(false);
  const viewport = useRef<SVGRectElement>(null);
  const card = Object.hasOwn(layout.pos, selected)
    ? layout.pos[selected]
    : null;

  // Use the actual SVG transform, including the margins added by preserveAspectRatio.
  function center(x: number, y: number) {
    const area = canvas.current;
    const svg = area?.querySelector("svg");
    const ct = svg?.getScreenCTM();
    if (!area || !svg || !ct) return;
    const image = svg.getBoundingClientRect();
    const size = area.getBoundingClientRect();
    const target = new DOMPoint(x, y).matrixTransform(ct);
    // Centering may add scrollbars. Correct for the new content area once.
    const apply = () =>
      position(
        area,
        panAxis(
          size.width,
          image.left - target.x,
          area.clientWidth / 2,
          zoom.current,
        ),
        panAxis(
          size.height,
          image.top - target.y,
          area.clientHeight / 2,
          zoom.current,
        ),
      );
    const { clientWidth, clientHeight } = area;
    apply();
    if (area.clientWidth !== clientWidth || area.clientHeight !== clientHeight)
      apply();
  }

  function navigate(e: PointerEvent<SVGSVGElement>) {
    const map = e.currentTarget;
    if (e.type === "pointerdown" && e.button === 0)
      map.setPointerCapture(e.pointerId);
    if (!map.hasPointerCapture(e.pointerId)) return;
    const ct = map.getScreenCTM();
    if (!ct) return;
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(ct.inverse());
    center(
      Math.max(-20, Math.min(layout.w - 20, p.x)),
      Math.max(-20, Math.min(layout.h - 20, p.y)),
    );
  }

  function track() {
    const area = canvas.current,
      box = viewport.current;
    if (!area || !box) return;
    const matrix = area.querySelector("svg")?.getScreenCTM();
    if (!matrix || !matrix.a || !matrix.d) return;
    const { left, top } = area.getBoundingClientRect();
    const bounds = new DOMPoint(left, top).matrixTransform(matrix.inverse());
    const x = Math.max(-20, bounds.x),
      y = Math.max(-20, bounds.y);
    box.setAttribute("x", String(x));
    box.setAttribute("y", String(y));
    box.setAttribute(
      "width",
      String(
        Math.max(
          0,
          Math.min(layout.w - 20, bounds.x + area.clientWidth / matrix.a) - x,
        ),
      ),
    );
    box.setAttribute(
      "height",
      String(
        Math.max(
          0,
          Math.min(layout.h - 20, bounds.y + area.clientHeight / matrix.d) - y,
        ),
      ),
    );
  }
  useLayoutEffect(() => {
    if (!showMap) return;
    const area = canvas.current!;
    const observer = new ResizeObserver(track);
    observer.observe(area);
    observer.observe(area.querySelector("svg")!);
    area.addEventListener("scroll", track, { passive: true });
    track();
    return () => {
      observer.disconnect();
      area.removeEventListener("scroll", track);
    };
  }, [showMap, layout]);

  const pan = useRef<{
    id: number;
    moved: boolean;
    x: number;
    y: number;
    left: number;
    top: number;
  } | null>(null);

  function beginPan(e: PointerEvent<HTMLDivElement>) {
    if (
      e.pointerType !== "mouse" ||
      pan.current ||
      (e.button !== 0 && e.button !== 1)
    )
      return;
    if (e.button === 0 && (e.target as Element).closest("[data-index]")) return;
    const el = e.currentTarget;
    const frame = el.getBoundingClientRect();
    if (
      e.clientX - frame.left >= el.clientWidth ||
      e.clientY - frame.top >= el.clientHeight
    )
      return;
    e.preventDefault();
    el.setPointerCapture(e.pointerId);
    const image = el.querySelector("svg")!.getBoundingClientRect();
    pan.current = {
      id: e.pointerId,
      moved: false,
      x: e.clientX,
      y: e.clientY,
      left: image.left - frame.left,
      top: image.top - frame.top,
    };
    el.dataset.panning = "true";
  }

  function movePan(e: PointerEvent<HTMLDivElement>) {
    const drag = pan.current;
    if (!drag || drag.id !== e.pointerId) return;
    const el = e.currentTarget;
    const frame = el.getBoundingClientRect();
    if (e.clientX !== drag.x || e.clientY !== drag.y) drag.moved = true;
    // Track exact origins instead of accumulating the browser's subpixel rounding.
    const x = panAxis(frame.width, drag.left, e.clientX - drag.x, zoom.current);
    const y = panAxis(frame.height, drag.top, e.clientY - drag.y, zoom.current);
    drag.left = x.before - x.scroll;
    drag.top = y.before - y.scroll;
    drag.x = e.clientX;
    drag.y = e.clientY;
    position(el, x, y);
  }

  function endPan(e: PointerEvent<HTMLDivElement>) {
    if (pan.current?.id !== e.pointerId) return;
    const clicked =
      e.type === "pointerup" && e.button === 0 && !pan.current.moved;
    pan.current = null;
    delete e.currentTarget.dataset.panning;
    if (clicked) onBackgroundClick?.();
  }

  function resize(factor: number, pointer?: WheelEvent) {
    const el = canvas.current;
    const svg = el?.querySelector("svg");
    if (!el || !svg) return;
    const next = Math.min(16, Math.max(0.5, zoom.current * factor));
    if (next === zoom.current) return;
    const frame = el.getBoundingClientRect();
    const image = svg.getBoundingClientRect();
    const ratio = next / zoom.current;
    const x = zoomAxis(
      frame.width,
      image.left - frame.left,
      pointer ? pointer.clientX - frame.left : undefined,
      ratio,
      next,
    );
    const y = zoomAxis(
      frame.height,
      image.top - frame.top,
      pointer ? pointer.clientY - frame.top : undefined,
      ratio,
      next,
    );
    if (pan.current) {
      pan.current.left = x.before - x.scroll;
      pan.current.top = y.before - y.scroll;
    }
    zoom.current = next;
    el.style.setProperty("--zoom", String(next));
    position(el, x, y);
  }

  function position(
    el: HTMLDivElement,
    x: ReturnType<typeof zoomAxis>,
    y: ReturnType<typeof zoomAxis>,
  ) {
    el.style.padding = `${y.before}px ${x.after}px ${y.after}px ${x.before}px`;
    el.scrollTo(x.scroll, y.scroll);
    track();
  }

  function reset() {
    const el = canvas.current;
    if (!el) return;
    zoom.current = 1;
    el.style.removeProperty("--zoom");
    el.style.removeProperty("padding");
    el.scrollTo(0, 0);
    track();
  }

  useLayoutEffect(() => {
    const el = diagram.current!;
    if (camera && !camera.restored) {
      const area = canvas.current!;
      const frame = area.getBoundingClientRect();
      const z = camera.zoom;
      zoom.current = z;
      area.style.setProperty("--zoom", String(z));
      position(
        area,
        panAxis(frame.width, 0, frame.width * (0.5 - camera.x * z), z),
        panAxis(frame.height, 0, frame.height * (0.5 - camera.y * z), z),
      );
      camera.restored = true;
    }
    function wheel(event: WheelEvent) {
      if (pan.current && !event.ctrlKey) event.preventDefault();
      if (!event.ctrlKey || !event.deltaY) return;
      event.preventDefault();
      resize(
        wheelFactor(event.deltaY, event.deltaMode, el.clientHeight),
        event,
      );
    }
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);

  return (
    <div className="diagram" ref={diagram}>
      <div
        className="canvas"
        ref={canvas}
        onPointerDown={beginPan}
        onPointerMove={movePan}
        onPointerUp={endPan}
        onPointerCancel={endPan}
        onLostPointerCapture={endPan}
      >
        {children}
      </div>
      {allHidden && (
        <p role="status" className="diagram-empty">
          この図のカードはすべて非表示です。「すべて再表示」で元に戻せます。
        </p>
      )}
      {showMap && (
        <svg
          className="minimap"
          viewBox={`-20 -20 ${layout.w} ${layout.h}`}
          role="img"
          aria-label="構成図の全体と表示範囲"
          onPointerDown={navigate}
          onPointerMove={navigate}
        >
          <title>クリックまたはドラッグで表示位置を移動</title>
          {layout.frames.map((f, i) => (
            <rect
              key={i}
              x={f.x}
              y={f.y}
              width={f.w}
              height={f.h}
              fill="#9baec921"
              stroke="#9baec9"
              vectorEffect="non-scaling-stroke"
            />
          ))}
          {layout.paths.map((path, i) => (
            <polyline
              key={i}
              points={path.map((p) => p.x + "," + p.y).join(" ")}
              fill="none"
              stroke="#8397ae"
              vectorEffect="non-scaling-stroke"
              strokeWidth={0.65}
            />
          ))}
          {Object.entries(layout.pos).map(([id, p]) => (
            <rect
              key={id}
              x={p.x}
              y={p.y}
              width="200"
              height="86"
              rx="9"
              fill={id === selected ? "#f48a15" : "#516e91"}
            />
          ))}
          <rect
            ref={viewport}
            fill="#15b6a826"
            stroke="#07887e"
            vectorEffect="non-scaling-stroke"
            strokeWidth="2"
          />
        </svg>
      )}
      <div
        className="zoom"
        title="余白をドラッグして図を移動。Ctrl＋ホイールで拡大・縮小"
      >
        <button aria-pressed={showMap} onClick={() => toggleMap(!showMap)}>
          ミニマップ
        </button>
        {card && (
          <button
            onClick={() => center(card.x + 100, card.y + 43)}
            title="選択したリソースを中央に表示"
          >
            選択を中央に
          </button>
        )}
        <button onClick={() => resize(1 / 1.3)} aria-label="縮小">
          −
        </button>
        <button onClick={reset}>全体表示</button>
        <button onClick={() => resize(1.3)} aria-label="拡大">
          ＋
        </button>
      </div>
    </div>
  );
}
