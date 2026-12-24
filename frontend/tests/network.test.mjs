import test from "node:test";
import assert from "node:assert/strict";
import { inspectPath, matchesPort } from "../src/network.ts";

const request = {
  protocol: "TCP",
  from: { group: "web", subnet: "left", ip: "10.10.1.16", port: 49152 },
  to: { group: "api", subnet: "right", ip: "10.10.2.8", port: 443 },
};

function sample() {
  const security = (owner, direction, peer) => ({
    kind: "sg",
    owner,
    source: owner,
    direction,
    peer,
    protocol: "TCP",
    start: 443,
    end: 443,
    action: "allow",
  });
  const acl = (owner, direction, cidr, start, end = start) => ({
    kind: "acl",
    owner,
    source: owner + direction,
    direction,
    cidr,
    protocol: "TCP",
    start,
    end,
    number: 100,
    action: "allow",
  });
  return {
    routes: [],
    subnets: {
      left: { vpc: "v", acl: "a", cidr: "10.10.1.0/24" },
      right: { vpc: "v", acl: "b", cidr: "10.10.2.0/24" },
    },
    acls: { a: {}, b: {} },
    groups: { web: { vpc: "v" }, api: { vpc: "v" } },
    rules: [
      security("web", "out", "api"),
      security("api", "in", "web"),
      acl("a", "out", "10.10.2.0/24", 443),
      acl("b", "in", "10.10.1.0/24", 443),
      acl("b", "out", "10.10.1.0/24", 49152, 65535),
      acl("a", "in", "10.10.2.0/24", 49152, 65535),
    ],
  };
}
const alone = {
  protocol: "TCP",
  from: { group: "web" },
  to: { group: "api", port: 443 },
};

test("SG-only scope uses outbound and inbound checks, and no reverse SG rules", () => {
  const network = sample();
  const result = inspectPath(network, alone);
  assert.equal(result.scope, "sg");
  assert.equal(result.status, "allow");
  assert.equal(result.checks.length, 2);
  network.rules.shift();
  assert.equal(inspectPath(network, alone).status, "deny");
  network.groups.web.defaultEgress = true;
  assert.equal(inspectPath(network, alone).status, "allow");
  network.rules[0].peer = "another";
  assert.equal(inspectPath(network, alone).status, "deny");
  network.groups.api.partial = true;
  assert.equal(inspectPath(network, alone).status, "unknown");
});

test("Both ACL directions must match, using the client's port for the return path", () => {
  const network = sample();
  const result = inspectPath(network, request);
  assert.equal(result.status, "allow");
  assert.equal(result.scope, "path");
  assert.equal(result.checks.filter((c) => c.rule?.kind === "acl").length, 4);
  for (const port of [49151, 49152, 65535, undefined]) {
    const path = { ...request, from: { ...request.from, port } };
    assert.equal(
      inspectPath(network, path).status,
      port === undefined ? "unknown" : port === 49151 ? "deny" : "allow",
    );
  }
  for (const idx of [2, 3, 4, 5]) {
    const changed = sample();
    changed.rules.splice(idx, 1);
    assert.equal(inspectPath(changed, request).status, "deny");
  }
});

test("ACL uses the first matching rule; unresolved earlier entries cannot be skipped", () => {
  const network = sample();
  const deny = { ...network.rules[3], number: 110, action: "deny" };
  network.rules.unshift(deny);
  assert.equal(inspectPath(network, request).status, "allow");
  deny.number = 90;
  const blocked = inspectPath(network, request);
  assert.equal(blocked.status, "deny");
  assert.equal(blocked.checks.find((c) => c.status === "deny")?.rule, deny);
  deny.cidr = undefined;
  assert.equal(inspectPath(network, request).status, "unknown");
  deny.protocol = "UDP";
  assert.equal(inspectPath(network, request).status, "allow");
  network.acls.b.partial = true;
  assert.equal(inspectPath(network, request).status, "unknown");
});

test("Subnet/SG inconsistencies, missing associations, invalid addresses and ports never imply permission", () => {
  const network = sample();
  for (const from of [
    { ip: "10.10.10.1" },
    { ip: "10.10.1.256" },
    { ip: "10.10.01.9" },
    { port: -1 },
    { port: 65536 },
    { port: 10.2 },
    { subnet: "" },
    { group: "" },
    { group: "toString" },
  ]) {
    assert.equal(
      inspectPath(network, { ...request, from: { ...request.from, ...from } })
        .status,
      "unknown",
    );
  }
  network.groups.web.vpc = "other";
  assert.equal(inspectPath(network, request).status, "unknown");
  network.subnets.left.vpc = "other";
  assert.equal(inspectPath(network, request).status, "unknown");
  network.groups.web.vpc = network.subnets.left.vpc = "v";
  delete network.subnets.right.acl;
  assert.equal(inspectPath(network, request).status, "unknown");
});

test("Within the same subnet ACLs are not consulted", () => {
  const network = sample();
  network.rules.length = 2;
  assert.equal(
    inspectPath(network, {
      ...request,
      to: { ...request.to, subnet: "left", ip: "10.10.1.3" },
    }).status,
    "allow",
  );
});

test("A default route does not replace local routing; more specific or incomplete routes need review", () => {
  const network = sample();
  const route = {
    source: "right",
    table: "t",
    kind: "IGW",
    target: "gateway",
    destination: "0.0.0.0/0",
    status: "configured",
    inherited: true,
  };
  network.routes.push(route);
  assert.equal(inspectPath(network, request).status, "allow");
  route.destination = "10.10.1.0/24";
  route.kind = "ENI";
  assert.equal(inspectPath(network, request).status, "unknown");
  route.status = "blocked";
  assert.equal(inspectPath(network, request).status, "deny");
  route.status = "unknown";
  route.destination = null;
  assert.equal(inspectPath(network, request).status, "unknown");
});

test("IPv6, missing IPs, UDP and ALL are independent of TCP and ICMP", () => {
  const network = sample();
  const query = {
    ...alone,
    protocol: "UDP",
    from: { ...alone.from, ip: "2001:db8::f" },
  };
  const [outbound, inbound] = network.rules;
  Object.assign(outbound, { protocol: "ALL", start: -1, end: -1 });
  Object.assign(inbound, {
    protocol: "UDP",
    peer: undefined,
    cidr: "2001:db8::/124",
  });
  assert.equal(inspectPath(network, query).status, "allow");
  for (const [ip, expected] of [
    ["2001:db8::10", "deny"],
    ["2001::db8::f", "unknown"],
    ["", "unknown"],
    ["10.0.0.1", "deny"],
  ]) {
    assert.equal(
      inspectPath(network, { ...query, from: { ...query.from, ip } }).status,
      expected,
    );
  }
  inbound.protocol = "UNKNOWN";
  assert.equal(inspectPath(network, query).status, "unknown");
  inbound.protocol = "ICMP";
  assert.equal(inspectPath(network, query).status, "deny");
});

test("Port search includes endpoints and ALL, but excludes ICMP types", () => {
  const rule = sample().rules.at(-1);
  assert.deepEqual(
    [49151, 49152, 65535].map((n) => matchesPort(rule, n)),
    [false, true, true],
  );
  assert.equal(matchesPort({ ...rule, protocol: "ICMP" }, 49152), false);
  assert.equal(matchesPort({ ...rule, protocol: "ALL" }, 80), true);
});

test("Filtering port zero respects a range starting at one", () => {
  assert.equal(
    matchesPort({ protocol: "TCP", start: 1, end: 65535 }, 0),
    false,
  );
});
test("Truncated route analysis cannot justify the local route assumption", () => {
  const network = sample();
  assert.equal(inspectPath(network, request, true).status, "unknown");
  assert.equal(inspectPath(network, alone, true).status, "allow");
});
test("An unresolved endpoint must not be treated as a known VPC endpoint association", () => {
  const network = sample();
  const route = {
    source: "left",
    target: null,
    kind: "VPCE",
    status: "unknown",
    destination: null,
    table: null,
    inherited: false,
  };
  network.routes.push(route);
  assert.equal(inspectPath(network, request).status, "unknown");
  Object.assign(route, { status: "configured", target: "vpce" });
  assert.equal(inspectPath(network, request).status, "allow");
});
test("Overlapping subnet CIDRs or identical endpoint addresses do not prove reachability", () => {
  const network = sample();
  const same = {
    ...request,
    to: { ...request.to, subnet: "left", ip: request.from.ip },
  };
  assert.equal(inspectPath(network, same).status, "unknown");
  network.subnets.right.cidr = "10.10.1.0/24";
  network.rules.slice(2).forEach((rule) => (rule.cidr = "10.10.1.0/24"));
  const overlap = { ...request, to: { ...request.to, ip: "10.10.1.3" } };
  assert.equal(inspectPath(network, overlap).status, "unknown");
});
