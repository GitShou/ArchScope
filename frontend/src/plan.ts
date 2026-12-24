type Module = {
  address?: string;
  resources?: {
    mode: string;
    type: string;
    address: string;
    values?: Record<string, unknown>;
    sensitive_values?: Record<string, unknown> | boolean;
  }[];
  child_modules?: Module[];
};

// Read only explicit non-sensitive identity fields. Reject unrelated module
// paths, including when an input mixes local and absolute addresses.
const subscript = /\[(?:\d+|"(?:[^"\\]|\\.)*")\]/g;
export function planIds(root: Module) {
  const hints = new Map<string, string>(),
    ambiguous = new Set<string>();
  function visit(module: Module, parent = "", depth = 0) {
    if (depth > 64) throw new Error("Plan depth");
    let prefix = parent;
    if (module.address) {
      const full = module.address + ".";
      const shape = full.replace(subscript, "");
      if (!/^(module\.[\w-]+\.)+$/.test(shape)) throw new Error("Plan module");
      if (parent && !full.startsWith(parent)) {
        if (!/^module\.[\w-]+\.$/.test(shape)) throw new Error("Plan prefix");
        prefix = parent + full;
      } else prefix = full;
    }
    for (const r of module.resources || []) {
      if (
        r.mode !== "managed" ||
        !r.type.startsWith("aws_") ||
        r.sensitive_values === true
      )
        continue;
      for (const field of ["arn", "id"]) {
        const value = r.values?.[field];
        if (
          typeof value !== "string" ||
          !value.trim() ||
          (r.sensitive_values && r.sensitive_values[field])
        )
          continue;
        const address = r.address.startsWith("module.")
          ? r.address
          : prefix + r.address;
        const shape = address.replace(subscript, "");
        if (
          address.length > 4096 ||
          !address.startsWith(prefix) ||
          !/^(?:module\.[\w-]+\.)*aws_\w+\.[\w-]+$/.test(shape) ||
          shape.split(".").at(-2) !== r.type
        )
          throw new Error("Plan address");
        if (hints.has(address) && hints.get(address) !== value)
          ambiguous.add(address);
        hints.set(address, value);
        break;
      }
    }
    module.child_modules?.forEach((c) => visit(c, prefix, depth + 1));
  }
  visit(root);
  for (const key of ambiguous) hints.delete(key);
  return Object.fromEntries(hints);
}
