type Status = "allow" | "deny" | "unknown";
export type Rule = {
  owner: string;
  source: string;
  direction: "in" | "out";
  kind: "sg" | "acl";
  protocol: string;
  start?: number;
  end?: number;
  peer?: string;
  cidr?: string;
  number?: number;
  action: Status;
};
export type Network = {
  routes: {
    source: string;
    target: string | null;
    table: string | null;
    destination: string | null;
    kind: string;
    status: "configured" | "unknown" | "blocked";
    inherited: boolean;
  }[];
  rules: Rule[];
  subnets: Record<string, { acl?: string; vpc?: string; cidr?: string }>;
  groups: Record<
    string,
    { vpc?: string; defaultEgress?: boolean; partial?: boolean }
  >;
  acls: Record<string, { partial?: boolean }>;
};
export type Endpoint = {
  group: string;
  subnet?: string;
  ip?: string;
  port?: number;
};
export type Flow = { from: Endpoint; to: Endpoint; protocol: "TCP" | "UDP" };
type Check = { name: string; status: Status; detail: string; rule?: Rule };
type Report = { scope: "sg" | "path"; status: Status; checks: Check[] };

// Represent a host and an entire subnet in the same form. With no specified
// host, only a rule covering the whole known subnet is a definite match.
type Range = { bits: number; first: bigint; last: bigint };
function parseIP(ip: string) {
  if (!ip || ip.length > 45) return;
  if (ip.includes(".")) {
    const prefix = ip.slice(0, ip.lastIndexOf(":") + 1);
    const bytes = ip.slice(prefix.length).split(".");
    if (
      bytes.length !== 4 ||
      bytes.some((x) => !/^(0|[1-9]\d{0,2})$/.test(x) || +x > 255)
    )
      return;
    const hex = bytes.map((x) => (+x).toString(16).padStart(2, "0")).join("");
    if (!prefix) return { bits: 32, value: BigInt("0x" + hex) };
    ip = prefix + hex.slice(0, 4) + ":" + hex.slice(4);
  }
  const [left, right, extra] = ip.split("::");
  if (extra !== undefined) return;
  const head = left ? left.split(":") : [];
  const tail = right ? right.split(":") : [];
  const fill = 8 - head.length - tail.length;
  if (right === undefined ? fill !== 0 : fill < 1) return;
  const words = [...head, ...Array<string>(fill).fill("0"), ...tail];
  if (words.some((x) => !/^[0-9a-f]{1,4}$/i.test(x))) return;
  return {
    bits: 128,
    value: BigInt("0x" + words.map((x) => x.padStart(4, "0")).join("")),
  };
}
function parseCIDR(cidr?: string): Range | undefined {
  if (!cidr) return;
  const [ip, mask, extra] = cidr.split("/");
  const address = parseIP(ip);
  if (
    !address ||
    extra !== undefined ||
    !/^(0|[1-9]\d{0,2})$/.test(mask) ||
    +mask > address.bits
  )
    return;
  const host = (1n << BigInt(address.bits - Number(mask))) - 1n;
  if (address.value & host) return;
  return {
    bits: address.bits,
    first: address.value,
    last: address.value | host,
  };
}
function contains(rule?: Range, other?: Range): boolean | undefined {
  if (!rule || !other) return;
  if (
    rule.bits !== other.bits ||
    rule.last < other.first ||
    rule.first > other.last
  )
    return false;
  if (rule.first <= other.first && rule.last >= other.last) return true;
}

function validPort(n: number | undefined, min = 1): n is number {
  return n !== undefined && Number.isInteger(n) && n >= min && n <= 65535;
}
function portMatch(rule: Rule, port?: number) {
  if (rule.protocol === "ALL") return true;
  if (rule.protocol !== "TCP" && rule.protocol !== "UDP") return false;
  if (!validPort(rule.start, 0) || !validPort(rule.end, rule.start)) return;
  if (port !== undefined) return rule.start <= port && port <= rule.end;
  if (rule.start <= 1 && rule.end === 65535) return true;
}
export function matchesPort(rule: Rule, port: number) {
  return validPort(port, 0) && portMatch(rule, port) === true;
}
type Side = Endpoint & { range?: Range; acl?: string; vpc?: string };

function matches(
  rule: Rule,
  protocol: string,
  port: number | undefined,
  peer: Side,
) {
  const address =
    rule.peer && !rule.cidr
      ? rule.peer === peer.group
      : !rule.peer
        ? contains(parseCIDR(rule.cidr), peer.range)
        : undefined;
  if (address === false) return false;
  if (rule.protocol === "UNKNOWN" || !rule.protocol) return;
  if (rule.protocol !== protocol && rule.protocol !== "ALL") return false;
  const portOK = portMatch(rule, port);
  if (portOK === false) return false;
  if (address && portOK) return true;
}

function firewall(
  network: Network,
  kind: Rule["kind"],
  direction: Rule["direction"],
  name: string,
  protocol: string,
  src: Side,
  dst: Side,
): Check {
  const self = direction === "out" ? src : dst;
  const other = direction === "out" ? dst : src;
  const owner = kind === "sg" ? self.group : self.acl;
  const owners = kind === "sg" ? network.groups : network.acls;
  const uncertain = (detail: string, rule?: Rule): Check => ({
    name,
    status: "unknown",
    detail,
    rule,
  });
  if (!owner || !Object.hasOwn(owners, owner))
    return uncertain("関連付けを確認できません");
  if (owners[owner].partial) return uncertain("ルールの一部を取得できません");
  if (
    kind === "sg" &&
    direction === "out" &&
    network.groups[owner].defaultEgress
  )
    return { name, status: "allow", detail: "既定の送信許可" };
  const rules = network.rules.filter(
    (r) => r.kind === kind && r.owner === owner && r.direction === direction,
  );
  if (kind === "acl") {
    const seen = new Set<number>();
    for (const r of rules) {
      if (
        !Number.isInteger(r.number) ||
        !r.number ||
        r.number < 1 ||
        r.number > 32766 ||
        seen.has(r.number)
      )
        return uncertain("ACL の適用順を特定できません");
      seen.add(r.number);
    }
    rules.sort((a, b) => a.number! - b.number!);
  }
  let unresolved: Check | undefined;
  for (const rule of rules) {
    const match = matches(rule, protocol, dst.port, other);
    if (match === false) continue;
    if (
      !match ||
      rule.action === "unknown" ||
      (kind === "sg" && rule.action !== "allow")
    ) {
      unresolved = uncertain(
        "IP・ポートまたはルールの情報が不足しています",
        rule,
      );
      // ACLs stop at the first match. An unknown higher-priority rule may
      // override the later result. SG rules are an unordered union of grants.
      if (kind === "acl") return unresolved;
    } else
      return {
        name,
        status: rule.action,
        rule,
        detail: kind === "acl" ? "最初に一致したルール" : "許可ルールに一致",
      };
  }
  return (
    unresolved ?? {
      name,
      status: "deny",
      detail: "一致する許可ルールがありません",
    }
  );
}

function localRoute(
  network: Network,
  from: Side,
  to: Side,
  limited: boolean,
): Check {
  const name = "往復の経路";
  const uncertain = (detail: string): Check => ({
    name,
    status: "unknown",
    detail,
  });
  if (!from.vpc || !to.vpc || from.vpc !== to.vpc)
    return uncertain("同一 VPC 内の経路を確認できません");
  if (from.subnet === to.subnet)
    return {
      name,
      status: "allow",
      detail: "同一サブネット内のため ACL は通過しません",
    };
  if (limited) return uncertain("経路の解析上限に達しました");
  for (const [src, dst] of [
    [from, to],
    [to, from],
  ]) {
    for (const route of network.routes) {
      if (
        route.source !== src.subnet ||
        route.kind === "DNS" ||
        (route.kind === "VPCE" &&
          route.status === "configured" &&
          route.target &&
          !route.destination)
      )
        continue;
      const range = parseCIDR(route.destination ?? undefined);
      if (contains(range, dst.range) === false) continue;
      // The implicit local route is more specific than a default gateway.
      if (range && range.last - range.first === (1n << BigInt(range.bits)) - 1n)
        continue;
      if (route.status === "blocked" && contains(range, dst.range))
        return { name, status: "deny", detail: "宛先の経路が遮断されています" };
      return uncertain("個別の経路または未解決の経路があります");
    }
  }
  return {
    name,
    status: "allow",
    detail: "同一 VPC のローカル経路を前提とします",
  };
}

export function inspectPath(
  network: Network,
  flow: Flow,
  routesLimited = false,
): Report {
  const scope = flow.from.subnet || flow.to.subnet ? "path" : "sg";
  const invalid = (detail: string): Report => ({
    scope,
    status: "unknown",
    checks: [{ name: "入力条件", status: "unknown", detail }],
  });
  if (
    !["TCP", "UDP"].includes(flow.protocol) ||
    !validPort(flow.to.port) ||
    (flow.from.port !== undefined && !validPort(flow.from.port))
  )
    return invalid("ポートは 1〜65535 の整数で指定してください");
  const sides: Side[] = [];
  for (const end of [flow.from, flow.to]) {
    if (!end.group || !Object.hasOwn(network.groups, end.group))
      return invalid("両側の SG を選択してください");
    const group = network.groups[end.group];
    const subnet =
      end.subnet && Object.hasOwn(network.subnets, end.subnet)
        ? network.subnets[end.subnet]
        : undefined;
    if (scope === "path" && !subnet)
      return invalid("送信元と宛先の両方のサブネットを選択してください");
    const block = parseCIDR(subnet?.cidr);
    if (subnet && (!subnet.vpc || group.vpc !== subnet.vpc || !block))
      return invalid("SG とサブネットの VPC または CIDR を確認できません");
    const ip = parseIP(end.ip ?? "");
    const range = ip
      ? { bits: ip.bits, first: ip.value, last: ip.value }
      : block;
    if (end.ip && (!ip || (block && !contains(block, range))))
      return invalid("IP アドレスの形式とサブネットの範囲を確認してください");
    sides.push({ ...end, range, acl: subnet?.acl, vpc: subnet?.vpc });
  }
  const [from, to] = sides;
  if (from.range && to.range && from.range.bits !== to.range.bits)
    return invalid("送信元と宛先の IP バージョンが異なります");
  if (from.ip && to.ip && from.range?.first === to.range?.first)
    return invalid("送信元と宛先に異なる IP アドレスを指定してください");
  if (
    from.subnet &&
    to.subnet &&
    from.subnet !== to.subnet &&
    from.vpc === to.vpc &&
    contains(
      parseCIDR(network.subnets[from.subnet].cidr),
      parseCIDR(network.subnets[to.subnet].cidr),
    ) !== false
  )
    return invalid("同じ VPC のサブネット範囲が重なっています");
  const check = (
    kind: Rule["kind"],
    direction: Rule["direction"],
    name: string,
    reverse = false,
  ) =>
    firewall(
      network,
      kind,
      direction,
      name,
      flow.protocol,
      reverse ? to : from,
      reverse ? from : to,
    );
  const checks = [
    check("sg", "out", "送信元 SG 送信"),
    check("sg", "in", "宛先 SG 受信"),
  ];
  if (scope === "path") {
    checks.push(localRoute(network, from, to, routesLimited));
    if (from.subnet !== to.subnet)
      checks.push(
        check("acl", "out", "往路・送信元 ACL 送信"),
        check("acl", "in", "往路・宛先 ACL 受信"),
        check("acl", "out", "復路・宛先 ACL 送信", true),
        check("acl", "in", "復路・送信元 ACL 受信", true),
      );
  }
  const status = checks.some((c) => c.status === "deny")
    ? "deny"
    : checks.some((c) => c.status === "unknown")
      ? "unknown"
      : "allow";
  return { scope, status, checks };
}
