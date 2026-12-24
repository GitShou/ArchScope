const step = (kind, label, repository, file, line, options = {}) => ({
  kind,
  label,
  repository,
  file,
  line,
  node: kind,
  status: "static",
  ...options,
});
const steps = [
  step("page", "Orders", "web", "app/orders/page.tsx", 4),
  step("hook", "useOrders", "web", "hooks.ts", 5),
  step("http", "GET /orders", "web", "client.ts", 7),
  step("proxy", "/orders → /api/orders", "web", "nginx.conf", 9),
  step("container", "orders • 8080 → 3000", "api", "Dockerfile", 15),
  step("infrastructure", "ECS task", "cloud", "infra.yml", 32, {
    status: "conditional",
  }),
  step("route", "GET /api/orders", "api", "routes.ts", 25),
  step("spec", "GET /api/orders", "api", "openapi.yaml", 11),
  step("handler", "listOrders", "api", "orders.ts", 34),
  step("database", "PostgreSQL • SELECT", "api", "orders.ts", 41, {
    branch: "if",
    status: "conditional",
  }),
  step("sdk", "S3 • GetObject", "api", "orders.ts", 44, {
    branch: "else",
    status: "inferred",
  }),
  step("database", "Redis", "api", "cache.ts", 50, {
    status: "unresolved",
    reason: "接続先が動的です",
    node: undefined,
  }),
];
export const flow = {
  id: "one",
  method: "GET",
  path: "/api/orders",
  status: "matched",
  steps,
};
const flows = [
  flow,
  {
    id: "two",
    method: "GET",
    path: "/api/orders",
    status: "ambiguous",
    reason: "接続先の候補が複数あります",
    steps: [
      {
        ...steps[2],
        status: "unresolved",
        candidates: ["route", "handler", "missing"],
      },
    ],
  },
  {
    id: "three",
    method: "GET",
    path: "/api/ghost",
    status: "spec_only",
    steps: [{ ...steps[7], label: "GET /api/ghost", node: undefined }],
  },
  {
    id: "four",
    method: "PUT",
    path: "/api/orders",
    status: "implementation_only",
    steps: [{ ...steps[6], label: "PUT /api/orders", node: undefined }],
  },
];
const languages = [
  {
    language: "TypeScript",
    total: 7,
    analyzed: 3,
    failed: 1,
    unsupported: 1,
    excluded: 2,
  },
];
const repositories = [
  {
    id: "web",
    languages,
    technologies: ["React"],
    issues: [
      { reason: "未対応", file: "view.sample" },
      { reason: "構文エラー", file: "bad.ts" },
    ],
    no_connections: 1,
  },
  {
    id: "api",
    languages,
    technologies: ["Express"],
    issues: [],
    no_connections: 2,
  },
  {
    id: "cloud",
    languages: [],
    technologies: [],
    issues: [],
    no_connections: 0,
  },
];
const nodes = Object.fromEntries(
  steps
    .filter((s) => s.node)
    .map((s) => [
      s.node,
      {
        id: s.node,
        logical_id: s.label,
        type: s.kind === "database" ? "CI::Endpoint::DB" : "CI::Code::Source",
        repository: s.repository,
        source: { template: s.file, line: 1 },
      },
    ]),
);
const edges = [
  "APP_REQUEST",
  "APP_ROUTE",
  "APP_CALL",
  "APP_STORAGE",
  "APP_SDK",
].map((kind, i) => ({
  kind,
  source_id: ["page", "http", "route", "handler", "handler"][i],
  target_id: ["http", "route", "handler", "database", "sdk"][i],
  status: "conditional",
}));
export const graph = {
  application: {
    version: 1,
    repositories,
    technologies: ["React", "Express", "PostgreSQL"],
    flows,
    changes: {
      previous: 7,
      added: ["Orders → PostgreSQL"],
      removed: ["Legacy → Cache"],
      unchanged: 5,
      partial: true,
    },
  },
  nodes,
  edges,
  code_operations: [],
  diagnostics: [],
  inferred: [
    {
      from: "handler",
      to: "sdk",
      operation: "GetObject",
      file: "orders.ts",
      line: 44,
      decision: "pending",
    },
  ],
};
