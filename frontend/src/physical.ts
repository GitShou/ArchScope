import type { Graph } from "./model";

type Edge = Graph["edges"][number];
type Item = Graph["nodes"][string];

// Both physical views use the same AWS components and forwarding paths.
const components: Record<string, RegExp> = {
  EC2: /^(Instance|NatGateway|InternetGateway|EgressOnlyInternetGateway|VPCEndpoint|TransitGateway|VPNGateway|VPNConnection|CustomerGateway|VPCPeeringConnection|ClientVpnEndpoint)$/,
  ElasticLoadBalancing: /^LoadBalancer$/,
  ElasticLoadBalancingV2: /^LoadBalancer$/,
  AutoScaling: /^AutoScalingGroup$/,
  RDS: /^(DBInstance|DBCluster|DBProxy)$/,
  DocDB: /^(DBInstance|DBCluster)$/,
  ElastiCache: /^(ReplicationGroup|CacheCluster|ServerlessCache)$/,
  ApiGateway: /^(RestApi|DomainName)$/,
  ApiGatewayV2: /^(Api|DomainName)$/,
  Serverless: /^(Function|Api|HttpApi|SimpleTable|StateMachine)$/,
  Lambda: /^Function$/,
  ECS: /^(Cluster|Service)$/,
  EKS: /^(Cluster|Nodegroup|FargateProfile)$/,
  S3: /^Bucket$/,
  DynamoDB: /^(Table|GlobalTable)$/,
  SQS: /^Queue$/,
  SNS: /^Topic$/,
  Events: /^(EventBus|Rule)$/,
  Scheduler: /^Schedule$/,
  StepFunctions: /^StateMachine$/,
  Route53: /^(HostedZone|RecordSet|RecordSetGroup)$/,
  CloudFront: /^Distribution$/,
  GlobalAccelerator: /^Accelerator$/,
  NetworkFirewall: /^Firewall$/,
  DirectConnect: /^(Connection|DirectConnectGateway)$/,
  Cognito: /^(UserPool|IdentityPool)$/,
  EFS: /^FileSystem$/,
  FSx: /^FileSystem$/,
  AppRunner: /^Service$/,
  AppSync: /^GraphQLApi$/,
  ElasticBeanstalk: /^Environment$/,
  Batch: /^(ComputeEnvironment|JobQueue)$/,
  ECR: /^Repository$/,
  OpenSearchService: /^Domain$/,
  OpenSearchServerless: /^Collection$/,
  SSM: /^(Parameter|Document)$/,
  WAFv2: /^WebACL$/,
  Redshift: /^Cluster$/,
  MQ: /^Broker$/,
  MSK: /^Cluster$/,
  Kinesis: /^Stream$/,
  MemoryDB: /^Cluster$/,
  Neptune: /^(DBCluster|DBInstance)$/,
};
const relay =
  /^AWS::(ElasticLoadBalancingV2::(Listener|ListenerRule|TargetGroup)|ApiGateway::(Method|Resource)|ApiGatewayV2::(Route|Integration))$/;
const flow = new Set([
  "TRAFFIC",
  "DNS",
  "DATA_ACCESS",
  "EVENT",
  "TRIGGER",
  "PUBLISH",
  "SERVICE_DNS",
  "INVOKE",
  "PROTECTS",
  "DEAD_LETTER",
]);
const group = "AWS::ElasticLoadBalancingV2::TargetGroup";

const systemComponent =
  /^(External::|OnPrem::|Manual::Group::|CI::Endpoint::(HTTP|DB)$|CI::Kubernetes::(Deployment|Service|DaemonSet|StatefulSet|Pod|Job|Ingress|CronJob)$)/;
const systemFlow = new Set([
  "APP_DATABASE",
  "APP_HTTP",
  "APP_DEPLOYMENT",
  "APP_ENV",
  "APP_WRAPPER",
  "HTTP",
  "DB",
  "TCP",
  "UDP",
  "TLS",
]);

export function physicalView(g: Graph, scope: "system" | "aws"): Graph {
  const bySource = new Map<string, Edge[]>();
  const flows = g.edges.filter(
    (e) =>
      e.status !== "inactive" &&
      (flow.has(e.kind) ||
        (scope === "system" &&
          (e.kind.startsWith("APP_") ||
            (systemFlow.has(e.kind) &&
              [e.source_id, e.target_id].some((id) =>
                systemComponent.test(g.nodes[id]?.type || ""),
              ))))),
  );
  const associated = new Set(
    flows
      .filter((e) => e.kind.startsWith("APP_"))
      .flatMap((e) => [e.source_id, e.target_id]),
  );
  const monitored = new Set(flows.flatMap((e) => [e.source_id, e.target_id]));
  for (const op of g.code_operations) monitored.add(op.to);
  const nodes = Object.fromEntries(
    Object.entries(g.nodes).filter(([id, n]) => {
      const [provider, service, kind] = n.type.split("::");
      if (provider !== "AWS")
        return (
          scope === "system" &&
          (associated.has(id) || systemComponent.test(n.type))
        );
      if (service === "Logs" || service === "CloudWatch")
        return monitored.has(id);
      return (
        Object.hasOwn(components, service) && components[service].test(kind)
      );
    }),
  );

  // A specific target registration is evidence of a forwarding destination.
  // Generic dependencies (including SG, environment and IAM references) never are.
  for (const [reference, r] of Object.entries(g.references || {})) {
    if (
      !["resolved", "conditional"].includes(r.status) ||
      r.resolved_target_ids.length !== 1
    )
      continue;
    const a = g.nodes[r.source_entity],
      b = g.nodes[r.resolved_target_ids[0]];
    if (!a || !b || a.state === "false" || b.state === "false") continue;
    const target =
      a.type === group &&
      /\/Targets\/\d+\/Id$/.test(r.path) &&
      /^AWS::(EC2::Instance|Lambda::Function|ElasticLoadBalancingV2::LoadBalancer)$/.test(
        b.type,
      );
    const scaling =
      b.type === group &&
      a.type === "AWS::AutoScaling::AutoScalingGroup" &&
      /\/(TargetGroupARNs|target_group_arns)(\/\d+)?$/.test(r.path);
    if (target || scaling)
      flows.push({
        kind: "TRAFFIC",
        source_id: target ? a.id : b.id,
        target_id: target ? b.id : a.id,
        reference,
        status:
          r.status === "conditional" ||
          a.state === "unknown" ||
          b.state === "unknown"
            ? "conditional"
            : "confirmed",
      });
  }
  for (const e of flows) {
    if (!bySource.has(e.source_id)) bySource.set(e.source_id, []);
    bySource.get(e.source_id)!.push(e);
  }
  const edges: Edge[] = [];
  for (const start of Object.keys(nodes)) {
    const pending = [...(bySource.get(start) || [])];
    const seen = new Set<string>();
    for (let i = 0; i < pending.length; i++) {
      const e = pending[i],
        dest = e.target_id;
      const key = JSON.stringify([dest, e.kind, e.status]);
      if (seen.has(key) || dest === start) continue;
      seen.add(key);
      if (nodes[dest]) {
        edges.push(e);
        continue;
      }
      const hop = g.nodes[dest];
      if (!hop || !relay.test(hop.type) || e.kind !== "TRAFFIC") continue;
      for (const next of bySource.get(dest) || []) {
        if (next.kind !== "TRAFFIC") continue;
        pending.push({
          ...next,
          source_id: start,
          via: [...(e.via || []), hop.logical_id],
          status:
            e.status === "conditional" || next.status === "conditional"
              ? "conditional"
              : "confirmed",
        });
      }
    }
  }
  return { ...g, nodes, edges };
}

export function settingsFor(g: Graph, id: string) {
  const related = new Set<string>();
  for (const r of Object.values(g.references || {})) {
    if (
      r.source_entity === id &&
      r.status === "resolved" &&
      r.resolved_target_ids.length === 1
    )
      related.add(r.resolved_target_ids[0]);
  }
  for (const e of g.edges) {
    if (e.status !== "confirmed") continue;
    if (
      e.source_id === id &&
      ["ASSOCIATION", "DEPENDENCY", "ROLE"].includes(e.kind)
    )
      related.add(e.target_id);
    if (e.target_id === id && e.kind === "CONTAINS") related.add(e.source_id);
  }
  return [...related]
    .map((k) => g.nodes[k])
    .filter(
      (n) =>
        n &&
        /^AWS::(IAM::|EC2::(SecurityGroup|Subnet|VPC|Image|LaunchTemplate|Volume)$|AutoScaling::LaunchConfiguration|.*::.*(ParameterGroup|SubnetGroup|Policy)$)/.test(
          n.type,
        ),
    );
}

export function componentLabel(n: Item) {
  const [provider, service, kind] = n.type.split("::");
  if (provider === "External") return "外部システム";
  if (provider === "OnPrem") return "オンプレミス";
  if (provider === "Manual") return "グループ";
  if (provider === "CI" && service === "Endpoint") return kind + " 接続先";
  if (provider === "CI" && service === "Kubernetes") return kind;
  if (service === "ElasticLoadBalancingV2" && kind === "LoadBalancer")
    switch (n.expected?.Type) {
      case "application":
        return "ALB";
      case "network":
        return "NLB";
      case "gateway":
        return "GWLB";
      default:
        return "Load Balancer";
    }
  if (n.type === "AWS::EC2::Instance") return "Amazon EC2";
  if (n.type === "AWS::AutoScaling::AutoScalingGroup")
    return "EC2 Auto Scaling";
  if (service === "EC2") return kind.replace(/Gateway$/, " Gateway");
  if (["RDS", "DocDB", "ECS", "EKS"].includes(service))
    return service + " · " + kind;
  return service || kind;
}
