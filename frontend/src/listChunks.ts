// Keep every row in the DOM so Tab, find-in-page, and assistive technology can
// still reach them. Browsers can skip layout and paint for offscreen chunks.
export function listChunks<T>(rows: T[], estimatedHeight: number) {
  if (rows.length < 500) return [{ items: rows, style: undefined }];
  const size = 50;
  const chunks = [];
  for (let i = 0; i < rows.length; i += size) {
    const items = rows.slice(i, i + size);
    chunks.push({
      items,
      style: {
        contentVisibility: "auto" as const,
        containIntrinsicBlockSize:
          "auto " + items.length * estimatedHeight + "px",
      },
    });
  }
  return chunks;
}
