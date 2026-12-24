import {
  useLayoutEffect,
  useRef,
  type ReactNode,
  type PointerEvent,
} from "react";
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
  camera,
  onBackgroundClick,
}: {
  children: ReactNode;
  camera?: Camera;
  onBackgroundClick?: () => void;
}) {
  const diagram = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLDivElement>(null);
  const zoom = useRef(1);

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
  }

  function reset() {
    const el = canvas.current;
    if (!el) return;
    zoom.current = 1;
    el.style.removeProperty("--zoom");
    el.style.removeProperty("padding");
    el.scrollTo(0, 0);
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
      <div
        className="zoom"
        title="余白をドラッグして図を移動。Ctrl＋ホイールで拡大・縮小"
      >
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
