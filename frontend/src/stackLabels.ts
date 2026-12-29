import type { Schema } from "./cloudformation";
import type { Graph } from "./model";

export type StackSource = {
  repository?: string;
  file: string;
  stack_name?: string;
  root_file?: string;
  root_name?: string;
};

export type StackLabels = ReadonlyMap<string, string>;
export type StackRepositories = ReadonlyMap<string, string>;

function namedFile(name?: string, file?: string) {
  return name && file && name !== file
    ? name + "（" + file + "）"
    : name || file;
}

// The same child template may be instantiated more than once, including
// underneath different parents. Keep the logical path independently of names.
export function stackCaption(
  id: string,
  source: StackSource,
  leafFirst = false,
) {
  const [, ...children] = id.split("/");
  const own = namedFile(source.stack_name, source.file);
  const root = namedFile(source.root_name, source.root_file);
  // A closed native select clips the end of long paths. Put the distinguishing
  // logical ID first there, retaining the full ancestry in the option.
  if (leafFirst && children.length) {
    const leaf = children.pop();
    const parent = [root, ...children].filter(Boolean).join(" › ");
    return [
      [leaf, own].filter(Boolean).join(" ・ "),
      [source.repository, parent].filter(Boolean).join(" / "),
    ]
      .filter(Boolean)
      .join(" ← ");
  }
  const path = children.length
    ? [root, ...children].filter(Boolean).join(" › ")
    : "";
  const caption = [path, own].filter(Boolean).join(" ・ ") || id;
  return [source.repository, caption].filter(Boolean).join(" / ");
}

// The parameters dialog also receives newly matched, flattened child schemas.
export function templateCaption(
  id: string,
  templates: Schema,
  repositories: StackRepositories,
) {
  const rootId = id.split("/")[0];
  const root = templates[rootId];
  const item = templates[id];
  return stackCaption(id, {
    repository: repositories.get(rootId),
    file: item.file,
    stack_name: item.stack_name,
    root_file: root?.file,
    root_name: root?.stack_name,
  });
}

export function graphStacks(graph?: Graph) {
  const labels = new Map<string, string>();
  const repositories = new Map<string, string>();
  const choices: [string, string][] = [];
  if (!graph?.cfn) return { labels, repositories, choices };
  // Old local HTML omits the schema's files. Only use source paths already
  // available in that snapshot, never inputs from another analysis.
  const byStack = new Map<string, Graph["nodes"][string]>();
  for (const node of Object.values(graph.nodes)) {
    const id = node.stack_id;
    if (id && !byStack.has(id) && Object.hasOwn(graph.cfn, id.split("/")[0]))
      byStack.set(id, node);
  }
  function fileOf(id: string) {
    const node = byStack.get(id);
    const file = node?.source?.template ?? "";
    const prefix = node?.repository && node.repository + "/";
    return prefix && file.startsWith(prefix) ? file.slice(prefix.length) : file;
  }
  for (const [id, node] of byStack) {
    const rootId = id.split("/")[0];
    const root = graph.cfn[rootId];
    const item = id === rootId ? root : root.children?.[id];
    if (node.repository) repositories.set(rootId, node.repository);
    const source = {
      repository: node.repository,
      file: item?.file || fileOf(id),
      stack_name: item?.stack_name,
      root_file: root.file || fileOf(rootId),
      root_name: root.stack_name,
    };
    const label = stackCaption(id, source);
    labels.set(id, label);
    choices.push([id, id === rootId ? label : stackCaption(id, source, true)]);
  }
  choices.sort((a, b) => a[1].localeCompare(b[1], "ja", { numeric: true }));
  return { labels, repositories, choices };
}

export function resourceContext(
  node: Pick<Graph["nodes"][string], "repository" | "stack_id">,
  labels: StackLabels,
) {
  const id = node.stack_id;
  return (
    (id && labels.get(id)) ||
    [node.repository, id?.split("__").at(-1)].filter(Boolean).join(" / ")
  );
}
