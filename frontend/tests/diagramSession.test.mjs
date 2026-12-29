import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate as flush } from "node:timers/promises";
import { shareScope, startSharing } from "../src/diagramSession.ts";
import { commitDiagram } from "../src/diagramCommit.ts";

const before = {
  layout: {
    pos: {
      a: { x: 10, y: 15 },
      b: { x: 250, y: 15 },
      outside: { x: 490, y: 15 },
    },
  },
  edit: { levels: { 2: { a: { x: 10, y: 15 } } } },
  graph: {
    nodes: {
      a: {
        type: "AWS::Lambda::Function",
        annotation: { label: "private-label", note: "private-detail" },
      },
      b: { type: "AWS::S3::Bucket", logical_id: "private-id" },
      outside: { type: "AWS::SQS::Queue" },
    },
  },
  lines: [
    { a: "a", b: "b", label: "private-line" },
    { a: "outside", b: "a", label: "private-external" },
  ],
  metrics: { overlaps: 0, crossings: 0 },
};
const version = {
  view_key: "local",
  run_id: 1,
  mode: 0,
  repository: "",
  instances: false,
  diagram: "work",
  revision: 2,
  context: "current",
  name: "private-diagram",
  roles: { a: "private-role" },
  intents: [{ name: "private-draft" }],
};
const scope = shareScope(before, ["a", "b"]);
const ticket = { share_id: "current", token: "private-token", expires_in: 600 };
const ops = [{ kind: "pin", ids: ["b"] }];
const pending = { status: "pending", proposal_id: "p", ops };
const submitted = { ...pending, status: "submitted" };
function session(
  t,
  handlers,
  preview = async () => ({ scene: before, operations: ops }),
  includeDiagnostics = false,
) {
  const calls = [],
    states = [],
    drafts = [];
  const active = startSharing({
    version,
    scope,
    includeDiagnostics,
    before,
    preview,
    send: async (path, method, body) => {
      calls.push([path, body]);
      assert.equal(method, "POST");
      if (handlers[path]) return handlers[path](body);
      if (path === "mcp/share") return ticket;
      return { status: "shared" };
    },
    update: (state) => states.push(state),
    receive: (...args) => drafts.push(args),
  });
  t.after(() => active.stop());
  return { ...active, calls, states, drafts };
}

test("local share and measurement payloads omit roles, names, notes, opaque ticket and out-of-scope cards", async (t) => {
  const s = session(t, { "mcp/poll": () => pending });
  await flush();
  assert.deepEqual(
    s.calls.map(([path]) => path),
    ["mcp/share", "mcp/poll", "mcp/render"],
  );
  const first = s.calls[0][1];
  assert.deepEqual(first.edges, [
    { source: "a", target: "b", status: "unresolved" },
  ]);
  assert.deepEqual(
    first.nodes.map((n) => [n.kind, n.fixed]),
    [
      ["compute", true],
      ["data", false],
    ],
  );
  assert.equal(first.omitted, 1);
  assert.equal(first.unresolved, 1);
  assert.doesNotMatch(JSON.stringify(s.calls), /private-|outside/);
});

test("diagnostics consent sends only a boolean for that share", async (t) => {
  const first = session(t, {}, undefined, true);
  await flush();
  const { include_diagnostics, ...body } = first.calls[0][1];
  assert.equal(include_diagnostics, true);
  assert.doesNotMatch(JSON.stringify(body), /diagnostic|outside|private-/);
  first.stop();
  const next = session(t, {});
  await flush();
  assert.equal("include_diagnostics" in next.calls[0][1], false);
});

test("page exit before share issuance revokes only the late ticket and never reopens it", async (t) => {
  const late = Promise.withResolvers();
  const old = session(t, { "mcp/share": () => late.promise });
  old.stop();
  const next = session(t, { "mcp/poll": () => submitted });
  late.resolve({ ...ticket, share_id: "old" });
  await flush();
  assert.deepEqual(old.calls.slice(1), [["mcp/revoke", { share_id: "old" }]]);
  assert.equal(old.states.at(-1), undefined);
  assert.equal(next.drafts[0][1].share_id, "current");
  assert.notEqual(old.calls[0][1].stamp, next.drafts[0][1].stamp);
});

test("a cancelled preview cannot report a late layout into manual editing", async (t) => {
  const late = Promise.withResolvers();
  const s = session(t, { "mcp/poll": () => pending }, () => late.promise);
  await flush();
  s.stop();
  late.resolve({ scene: before, operations: ops });
  await flush();
  assert.deepEqual(
    s.calls.map(([path]) => path),
    ["mcp/share", "mcp/poll", "mcp/revoke"],
  );
  assert.deepEqual(s.drafts, []);
});

test("disconnect preserves a submission for approval but retires the key and ends the share on discard", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const replies = [submitted, { ...submitted, agent_disconnected: true }];
  const s = session(t, { "mcp/poll": () => replies.shift() });
  await flush();
  assert.equal(s.states.at(-1).ticket.token, ticket.token);
  t.mock.timers.tick(1200);
  await flush();
  assert.equal(s.states.at(-1).ticket.token, "");
  assert.ok(s.states.at(-1).reply.agent_disconnected);
  assert.equal(s.drafts.length, 1);
  assert.equal(s.drafts[0][1].proposal_id, "p");
  await s.discard();
  assert.equal(s.states.at(-1), undefined);
  assert.deepEqual(s.drafts.at(-1), [[]]);
  assert.deepEqual(s.calls.slice(3), [["mcp/revoke", { share_id: "current" }]]);
});

test("a hung discard releases the lock on cancel and clears the submitted draft exactly once", async (t) => {
  const late = Promise.withResolvers();
  const s = session(t, {
    "mcp/poll": () => submitted,
    "mcp/discard": () => late.promise,
  });
  await flush();
  const discarding = s.discard();
  assert.ok(s.states.at(-1).discarding);
  s.stop();
  assert.equal(s.states.at(-1), undefined);
  const transitions = s.states.length;
  late.resolve({});
  await discarding;
  assert.equal(s.states.length, transitions);
  assert.deepEqual(
    s.drafts.map(([items]) => items),
    [ops, []],
  );
});

test("discard invalidates an already pending poll without ending the replacement proposal", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const old = Promise.withResolvers();
  const replies = [
    submitted,
    old.promise,
    { ...submitted, proposal_id: "replacement" },
  ];
  const s = session(t, { "mcp/poll": () => replies.shift() });
  await flush();
  t.mock.timers.tick(1200);
  await s.discard();
  old.resolve(submitted);
  await flush();
  assert.deepEqual(
    s.drafts.map(([, grant]) => grant?.proposal_id),
    ["p", undefined, "replacement"],
  );
});

test("a lost heartbeat ends sharing without trusting a late poll", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const late = Promise.withResolvers();
  const s = session(t, { "mcp/poll": () => late.promise });
  await flush();
  t.mock.timers.tick(10000);
  assert.equal(s.states.at(-1), undefined);
  late.resolve(submitted);
  await flush();
  assert.deepEqual(s.drafts, []);
});

test("a slow poll never extends the heartbeat or the server's remaining lifetime", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"] });
  for (const expires_in of [600, 3]) {
    const late = Promise.withResolvers();
    const s = session(t, { "mcp/poll": () => late.promise });
    await flush();
    t.mock.timers.tick(Math.min(10, expires_in) * 1000 - 500);
    late.resolve({ ...submitted, expires_in });
    await flush();
    assert.equal(s.drafts.length, 1);
    t.mock.timers.tick(500);
    assert.equal(s.states.at(-1), undefined);
    assert.deepEqual(s.drafts.at(-1), [[]]);
    assert.deepEqual(s.calls.at(-1), ["mcp/revoke", { share_id: "current" }]);
  }
});

test("only the same proposal and operations may reuse a measured layout", async (t) => {
  const result = { scene: before, operations: ops };
  for (const [reply, expected] of [
    [submitted, result],
    [{ ...submitted, proposal_id: "other" }, undefined],
    [{ ...submitted, ops: [{ kind: "pin", ids: ["a"] }] }, undefined],
  ]) {
    const s = session(
      t,
      { "mcp/poll": () => pending, "mcp/render": () => reply },
      async () => result,
    );
    await flush();
    assert.equal(s.drafts[0][2], expected);
    s.stop();
  }
});

test("diagram writes recover lost replies by action ID and never repeat the mutation", async () => {
  for (const method of ["PUT", "POST"]) {
    const calls = [];
    const send = async (path, verb = "GET") => {
      calls.push([verb, path]);
      if (verb !== "GET") throw Error("lost");
      return version;
    };
    assert.equal(
      await commitDiagram(send, "diagrams/1", method, { action_id: "a" }),
      version,
    );
    assert.deepEqual(calls, [
      [method, "diagrams/1"],
      ["GET", "diagram-actions/a"],
    ]);
    await assert.rejects(
      commitDiagram(
        async (path) => {
          throw Error(path);
        },
        "diagrams/1",
        method,
        { action_id: "a" },
      ),
      /diagrams\/1/,
    );
  }
});
