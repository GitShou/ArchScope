import {
  Component,
  useLayoutEffect,
  type RefObject,
  useState,
  useRef,
  type ReactNode,
  type PointerEvent,
} from "react";
import type { Layout } from "./layout";
import type { ConnectionView } from "./ConnectionExplorer";
import {
  connectionZoom,
  panAxis,
  positionAxis,
  wheelFactor,
  zoomAxis,
} from "./zoom";

type Camera = {
  zoom: number;
  fit?: number;
  x: number;
  y: number;
  restored?: boolean;
};

type DetailFrame = { fit: number; center: DOMPoint };
type DetailProps = {
  open: boolean;
  canvas: RefObject<HTMLDivElement | null>;
  restore: (previous: DetailFrame) => void;
};

// The grid changes width when the details panel opens or closes. Read the
// previous center before the browser can clamp scrollLeft to the new bounds.
class DetailTransition extends Component<
  DetailProps,
  unknown,
  DetailFrame | null
> {
  getSnapshotBeforeUpdate(prev: DetailProps) {
    if (prev.open === this.props.open) return null;
    const area = this.props.canvas.current;
    const svg = area?.querySelector("svg");
    const matrix = svg?.getScreenCTM();
    if (!area || !svg || !matrix?.a || !matrix.d) return null;
    const frame = area.getBoundingClientRect();
    const view = svg.viewBox.baseVal;
    return {
      fit: Math.min(frame.width / view.width, frame.height / view.height),
      center: new DOMPoint(
        frame.left + area.clientWidth / 2,
        frame.top + area.clientHeight / 2,
      ).matrixTransform(matrix.inverse()),
    };
  }

  componentDidUpdate(
    _: DetailProps,
    _state: unknown,
    previous?: DetailFrame | null,
  ) {
    if (previous) this.props.restore(previous);
  }

  render() {
    return null;
  }
}

export function captureCamera() {
  const el = document.querySelector<HTMLElement>(".canvas");
  const svg = el?.querySelector("svg");
  if (!el || !svg) return;
  const f = el.getBoundingClientRect(),
    s = svg.getBoundingClientRect();
  if (!s.width || !s.height) return;
  return {
    zoom: Number(el.style.getPropertyValue("--zoom") || 1),
    fit: Number(el.style.getPropertyValue("--fit") || 1),
    x: (f.left + f.width / 2 - s.left) / s.width,
    y: (f.top + f.height / 2 - s.top) / s.height,
  };
}
export function ZoomCanvas({
  children,
  layout,
  selected,
  camera,
  connection,
  allHidden,
  onBackgroundClick,
}: {
  children: ReactNode;
  layout: Layout;
  selected: string;
  camera?: Camera;
  connection?: ConnectionView;
  allHidden?: boolean;
  onBackgroundClick?: () => void;
}) {
  const diagram = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLDivElement>(null);
  const zoom = useRef(1);
  const maxZoom = useRef(16);
  // User zoom is independent of the fit correction for the details column.
  const fit = useRef(1);
  const scale = () => zoom.current * fit.current;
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
        positionAxis(
          size.width,
          image.left - target.x + area.clientWidth / 2,
          scale(),
        ),
        positionAxis(
          size.height,
          image.top - target.y + area.clientHeight / 2,
          scale(),
        ),
      );
    const { clientWidth, clientHeight } = area;
    apply();
    if (area.clientWidth !== clientWidth || area.clientHeight !== clientHeight)
      apply();
  }

  function restoreDetails(previous: DetailFrame) {
    const area = canvas.current!;
    const frame = area.getBoundingClientRect();
    const next = Math.min(frame.width / layout.w, frame.height / layout.h);
    if (!next || !previous.fit) return;
    fit.current *= previous.fit / next;
    area.style.setProperty("--fit", String(fit.current));
    if (card) center(card.x + 100, card.y + 43);
    else center(previous.center.x, previous.center.y);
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
    const x = panAxis(frame.width, drag.left, e.clientX - drag.x, scale());
    const y = panAxis(frame.height, drag.top, e.clientY - drag.y, scale());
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
    const next = Math.min(
      maxZoom.current,
      Math.max(0.5, zoom.current * factor),
    );
    if (next === zoom.current) return;
    const frame = el.getBoundingClientRect();
    const image = svg.getBoundingClientRect();
    const ratio = next / zoom.current;
    const x = zoomAxis(
      frame.width,
      image.left - frame.left,
      pointer ? pointer.clientX - frame.left : undefined,
      ratio,
      next * fit.current,
    );
    const y = zoomAxis(
      frame.height,
      image.top - frame.top,
      pointer ? pointer.clientY - frame.top : undefined,
      ratio,
      next * fit.current,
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
    // Large margins must scroll without stretching the viewport itself.
    el.style.setProperty(
      "--canvas-padding",
      `${y.before}px ${x.after}px ${y.after}px ${x.before}px`,
    );
    el.scrollTo(x.scroll, y.scroll);
    track();
  }

  function reset() {
    const el = canvas.current;
    if (!el) return;
    zoom.current = 1;
    fit.current = 1;
    el.style.removeProperty("--fit");
    el.style.removeProperty("--zoom");
    el.style.removeProperty("--canvas-padding");
    el.scrollTo(0, 0);
    track();
  }

  function revealConnectionDiagram(area: HTMLElement, frame: DOMRect) {
    // In a short, stacked dialog the list controls can scroll the whole
    // diagram off screen. Reveal it without moving the page behind it.
    const dialog = area.closest("dialog");
    if (dialog && dialog.scrollHeight > dialog.clientHeight) {
      const top = dialog.getBoundingClientRect().top + dialog.clientTop;
      const bottom = top + dialog.clientHeight;
      if (frame.height > dialog.clientHeight)
        dialog.scrollTop +=
          frame.top + frame.height / 2 - (top + bottom) / 2;
      else if (frame.top < top) dialog.scrollTop += frame.top - top;
      else if (frame.bottom > bottom)
        dialog.scrollTop += frame.bottom - bottom;
    }
  }

  const origin = connection?.root;
  const limit = connection?.limit;
  const focus = connection?.focus;
  useLayoutEffect(() => {
    if (origin === undefined || !focus) return;
    const area = canvas.current!;
    const id = focus === "root" ? origin : focus.id;
    const target = Object.hasOwn(layout.pos, id) ? layout.pos[id] : null;
    const applyFocus = () => {
      const frame = area.getBoundingClientRect();
      if (!frame.width || !frame.height) return false;
      // List navigation only moves the diagram. Range and root changes
      // start a fresh view, falling back to fit when the root is hidden.
      if (focus === "root") {
        reset();
        maxZoom.current = 16;
        if (!target) return true;
        const bar = diagram
          .current!.querySelector(".zoom")!
          .getBoundingClientRect();
        const next = connectionZoom(
          frame.width,
          frame.height,
          frame.bottom - bar.top,
          layout,
        );
        // A long chain can need more than the usual 16x to be legible.
        maxZoom.current = Math.max(16, next);
        zoom.current = next;
        area.style.setProperty("--zoom", String(next));
      }
      if (target) {
        center(target.x + 100, target.y + 43);
        revealConnectionDiagram(area, frame);
      }
      return true;
    };
    // Synchronous grid layouts mount before showModal gives the dialog a size.
    // Observe only until the first measurement, never on ordinary pan or zoom.
    if (applyFocus()) return;
    const observer = new ResizeObserver(() => {
      if (applyFocus()) observer.disconnect();
    });
    observer.observe(area);
    return () => observer.disconnect();
  }, [origin, limit, focus]);

  useLayoutEffect(() => {
    const el = diagram.current!;
    if (camera && !camera.restored) {
      const area = canvas.current!;
      const frame = area.getBoundingClientRect();
      zoom.current = camera.zoom;
      fit.current = camera.fit ?? 1;
      const z = scale();
      area.style.setProperty("--zoom", String(zoom.current));
      area.style.setProperty("--fit", String(fit.current));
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
    // A new window size has its own fit. Otherwise opening in two columns
    // and closing in one would compound the previous width ratio each time.
    function refit() {
      if (fit.current === 1) return;
      const area = canvas.current!;
      const frame = area.getBoundingClientRect();
      const image = area.querySelector("svg")!.getBoundingClientRect();
      const ratio = 1 / fit.current;
      fit.current = 1;
      area.style.removeProperty("--fit");
      position(
        area,
        zoomAxis(
          frame.width,
          image.left - frame.left,
          undefined,
          ratio,
          zoom.current,
        ),
        zoomAxis(
          frame.height,
          image.top - frame.top,
          undefined,
          ratio,
          zoom.current,
        ),
      );
    }
    window.addEventListener("resize", refit);
    el.addEventListener("wheel", wheel, { passive: false });
    return () => {
      window.removeEventListener("resize", refit);
      el.removeEventListener("wheel", wheel);
    };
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
        <div className="canvas-content">{children}</div>
      </div>
      <DetailTransition
        open={!!onBackgroundClick}
        canvas={canvas}
        restore={restoreDetails}
      />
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
