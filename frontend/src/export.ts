import { shortLabel, drawio, type Projection } from "./share";
/** Export the reviewed diagram only, excluding history and inspector data. */
export async function downloadFigure(
  format: "svg" | "png" | "drawio",
  run: number,
  data: Projection,
  local = false,
) {
  const source = document.querySelector<SVGSVGElement>(".canvas svg");
  if (!source) throw Error("図の配置完了後に再実行してください");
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
  const positions: { x: number; y: number }[] = [];
  groups.forEach((group) => {
    const index = Number(group.dataset.index);
    const node = data.nodes[index];
    const m = group.transform.baseVal.getItem(0).matrix;
    positions[index] = { x: m.e, y: m.f };
    group.setAttribute("aria-label", node.name);
    group.querySelector("title")!.textContent = node.name;
    const labels = group.querySelectorAll("text");
    if (!local)
      labels[0].textContent = node.type.split("::").pop()!.slice(0, 19);
    labels[1].textContent = shortLabel(node.name);
  });
  edges.forEach((group) => {
    if (!local)
      group.querySelector("text")!.textContent =
        data.edges[Number(group.dataset.edge)].label +
        (group.dataset.count ? " ×" + group.dataset.count : "");
  });
  if (!local)
    svg.querySelectorAll<SVGGElement>("g[data-boundary]").forEach((group) => {
      group.querySelector("text")!.textContent = group.dataset.boundary!;
    });
  const xml = new XMLSerializer().serializeToString(svg);
  let blob = new Blob([xml], { type: "image/svg+xml;charset=utf-8" });
  if (format === "drawio")
    blob = new Blob([drawio(data, positions)], { type: "application/xml" });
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
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "archscope-" + run + "." + format;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 3000);
}
