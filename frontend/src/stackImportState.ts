// A batch can finish after closing or resetting the dialog. Own its server
// preview as soon as the response arrives, even before React renders it.
export function stackPreviewSession(discard: (id: string) => void) {
  let closed = false;
  let current: string | undefined;
  function clear() {
    if (current) discard(current);
    current = undefined;
  }
  return {
    accept(id: string) {
      if (closed) {
        discard(id);
        return false;
      }
      if (current !== id) clear();
      current = id;
      return true;
    },
    clear,
    close() {
      closed = true;
      clear();
    },
  };
}

export function stackPage(
  previous: string[],
  next: string[],
  selected: string[],
) {
  const available = new Set([...previous, ...next]);
  return {
    stacks: [...available].sort(),
    selected: selected.filter((name) => available.has(name)),
  };
}
