import { shortLabel, drawio, type Projection } from "./share";
import { fitText, type Layout } from "./layout";

// A bundled trunk is split into several SVG polylines. Keep the original
// ordered routes in memory, without adding raw node IDs to exported SVGs.
const layouts = new WeakMap<SVGSVGElement, { layout: Layout; ids: string[] }>();
export function bindLayout(svg: SVGSVGElement, layout: Layout, ids: string[]) {
  layouts.set(svg, { layout, ids });
}

export function displayPositions() {
  const el = document.querySelector<SVGSVGElement>(".canvas svg");
  const rendered = el && layouts.get(el);
  if (!rendered) throw Error("図の配置完了後に再実行してください");
  return rendered.layout.pos;
}
export function downloadBlob(blob: Blob, filename: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 3000);
}

export function downloadDrawio(
  data: Projection,
  layout: Layout,
  ids: string[],
  local: boolean,
  filename: string,
) {
  const positions = ids.map((id) => layout.pos[id]);
  const xml = drawio(data, positions, {
    local,
    paths: layout.paths,
    frames: layout.frames,
  });
  downloadBlob(
    new Blob([xml], { type: "application/xml;charset=utf-8" }),
    filename,
  );
}
/** Export the reviewed diagram only, excluding history and inspector data. */
export async function downloadFigure(
  format: "svg" | "png" | "drawio",
  run: number,
  data: Projection,
  local = false,
  signal?: AbortSignal,
) {
  const source = document.querySelector<SVGSVGElement>(".canvas svg");
  if (!source) throw Error("図の配置完了後に再実行してください");
  if (format === "drawio") {
    const rendered = layouts.get(source);
    if (!rendered) throw Error("図の配置完了後に再実行してください");
    return downloadDrawio(
      data,
      rendered.layout,
      rendered.ids,
      local,
      "archscope-" + run + ".drawio",
    );
  }
  const svg = source.cloneNode(true) as SVGSVGElement;
  const box = source.viewBox.baseVal;
  const w = Math.ceil(box.width),
    h = Math.ceil(box.height);
  svg.removeAttribute("style");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  svg.setAttribute("font-family", "system-ui, sans-serif");
  svg
    .querySelectorAll("[tabindex]")
    .forEach((el) => el.removeAttribute("tabindex"));
  const groups = Array.from(svg.querySelectorAll<SVGGElement>("g[data-index]"));
  const edges = Array.from(svg.querySelectorAll<SVGGElement>("g[data-edge]"));
  if (groups.length !== data.nodes.length || edges.length !== data.edges.length)
    throw Error("配置の更新後に再実行してください");
  groups.forEach((group) => {
    const index = Number(group.dataset.index);
    const node = data.nodes[index];
    group.setAttribute("aria-label", node.name);
    group.querySelector("title")!.textContent = node.name;
    const labels = group.querySelectorAll("text");
    if (!local) {
      const physical = labels[1].getAttribute("x") === "100";
      const type = node.type.split("::").pop()!.slice(0, 19);
      const name = shortLabel(node.name);
      const replace = (
        label: SVGTextElement,
        text: string,
        max: number,
        size: number,
      ) => {
        label.textContent = text;
        label.setAttribute("font-size", String(size));
        const limit = fitText(text, max, size);
        if (limit) {
          label.setAttribute("textLength", String(limit));
          label.setAttribute("lengthAdjust", "spacingAndGlyphs");
        } else label.removeAttribute("textLength");
      };
      replace(labels[0], type, physical ? 186 : 141, 13);
      // Remove the entire local name, including all wrapped tspan children.
      replace(labels[1], name, physical ? 182 : 170, 15);
      labels[1].setAttribute("y", physical ? "63" : "66");
    }
  });
  edges.forEach((group) => {
    if (!local) {
      const caption = group.querySelector("text")!;
      caption.removeAttribute("textLength");
      caption.textContent =
        data.edges[Number(group.dataset.edge)].label +
        (group.dataset.count ? " ×" + group.dataset.count : "");
    }
  });
  if (!local)
    svg.querySelectorAll<SVGGElement>("g[data-boundary]").forEach((group) => {
      const caption = group.querySelector("text")!;
      caption.removeAttribute("textLength");
      caption.textContent = group.dataset.boundary!;
    });
  const xml = new XMLSerializer().serializeToString(svg);
  let blob = new Blob([xml], { type: "image/svg+xml;charset=utf-8" });
  if (format === "png") {
    const scale = Math.min(
      2,
      8192 / Math.max(w, h),
      Math.sqrt(16000000 / (w * h)),
    );
    const image = new Image();
    const url = URL.createObjectURL(blob);
    try {
      image.src = url;
      await image.decode();
      const canvas = document.createElement("canvas");
      canvas.width = Math.ceil(w * scale);
      canvas.height = Math.ceil(h * scale);
      const ctx = canvas.getContext("2d");
      if (!ctx) throw Error("PNG 出力に失敗しました");
      ctx.fillStyle = "white";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
      blob = await new Promise<Blob>((resolve, reject) =>
        canvas.toBlob(
          (b) => (b ? resolve(b) : reject(Error("PNG 出力に失敗しました"))),
          "image/png",
        ),
      );
    } finally {
      URL.revokeObjectURL(url);
    }
  }
  if (signal?.aborted) return;
  downloadBlob(blob, "archscope-" + run + "." + format);
}
