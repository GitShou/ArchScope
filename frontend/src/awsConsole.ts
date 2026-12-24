import type { Graph } from "./model";

type Inventory = NonNullable<Graph["inventory"]>;
type Item = Inventory["items"][number];
export type Comparison = NonNullable<Graph["comparison"]>[number];
export type Evidence = NonNullable<Comparison["instances"]>[number];
export type Target = NonNullable<Graph["targets"]>[number];

// Resolve identifiers strictly against the selected run, never current settings.
export function liveInventory(graph: Graph, target?: Target) {
  const inv = graph.inventory;
  if (
    !inv ||
    inv.source !== "live" ||
    typeof inv.account !== "string" ||
    !/^\d{12}$/.test(inv.account) ||
    typeof inv.region !== "string" ||
    !/^[a-z]{2}(?:-[a-z]+)+-\d+$/.test(inv.region) ||
    !Array.isArray(inv.items)
  )
    return;
  if (graph.targets && !target) return;
  if (
    target &&
    (target.error ||
      target.inventory !== inv ||
      target.account !== inv.account ||
      target.region !== inv.region)
  )
    return;
  return inv;
}

const token = /^[A-Za-z0-9_-][A-Za-z0-9._-]*$/;
const ec2Id = (prefix: string) =>
  new RegExp("^" + prefix + "-(?:[0-9a-f]{8}|[0-9a-f]{17})$");
const encode = encodeURIComponent;

// Explicit service routes only. Never forward a console URL from inventory,
// a tag, Plan, annotation or snapshot. An unrecognized shape keeps its ID.
type Route = (item: Item, inv: Inventory) => string | undefined;
function regional(path: string, fragment = "", region?: string) {
  if (!region) return;
  return (
    "https://" +
    region +
    ".console.aws.amazon.com/" +
    path +
    "?region=" +
    region +
    (fragment ? "#" + fragment : "")
  );
}

function fragment(
  path: string,
  prefix: string,
  pattern = token,
  suffix = "",
): Route {
  return ({ id }, inv) =>
    pattern.test(id)
      ? regional(path, prefix + encode(id) + suffix, inv.region)
      : undefined;
}
const globalRoute =
  (prefix: string, pattern: RegExp, suffix = ""): Route =>
  ({ id }) =>
    pattern.test(id)
      ? "https://console.aws.amazon.com/" + prefix + encode(id) + suffix
      : undefined;

function arnRoute(
  service: string,
  pattern: RegExp,
  path: string,
  prefix: string,
): Route {
  return ({ id }, inv) => {
    const start =
      "arn:aws:" + service + ":" + inv.region + ":" + inv.account + ":";
    if (id.startsWith(start) && pattern.test(id.slice(start.length)))
      return regional(path, prefix + encode(id), inv.region);
  };
}

const routes: Record<string, Route> = {
  "AWS::EC2::Instance": fragment(
    "ec2/home",
    "InstanceDetails:instanceId=",
    ec2Id("i"),
  ),
  "AWS::EC2::Volume": fragment(
    "ec2/home",
    "VolumeDetails:volumeId=",
    ec2Id("vol"),
  ),
  "AWS::EC2::SecurityGroup": fragment(
    "ec2/home",
    "SecurityGroup:groupId=",
    ec2Id("sg"),
  ),
  "AWS::EC2::VPC": fragment(
    "vpcconsole/home",
    "VpcDetails:VpcId=",
    ec2Id("vpc"),
  ),
  "AWS::EC2::Subnet": fragment(
    "vpcconsole/home",
    "SubnetDetails:subnetId=",
    ec2Id("subnet"),
  ),
  "AWS::EC2::RouteTable": fragment(
    "vpcconsole/home",
    "RouteTableDetails:RouteTableId=",
    ec2Id("rtb"),
  ),
  "AWS::EC2::InternetGateway": fragment(
    "vpcconsole/home",
    "InternetGateway:internetGatewayId=",
    ec2Id("igw"),
  ),
  "AWS::EC2::NatGateway": fragment(
    "vpcconsole/home",
    "NatGatewayDetails:natGatewayId=",
    ec2Id("nat"),
  ),
  "AWS::EC2::VPCEndpoint": fragment(
    "vpcconsole/home",
    "EndpointDetails:vpcEndpointId=",
    ec2Id("vpce"),
  ),
  "AWS::ElasticLoadBalancingV2::LoadBalancer": arnRoute(
    "elasticloadbalancing",
    /^loadbalancer\/(app|net|gwy)\/[\w-]+\/[a-f0-9]+$/,
    "ec2/home",
    "LoadBalancer:loadBalancerArn=",
  ),
  "AWS::ElasticLoadBalancingV2::TargetGroup": arnRoute(
    "elasticloadbalancing",
    /^targetgroup\/[\w-]+\/[a-f0-9]+$/,
    "ec2/home",
    "TargetGroup:targetGroupArn=",
  ),
  "AWS::RDS::DBInstance": fragment(
    "rds/home",
    "database:id=",
    token,
    ";is-cluster=false",
  ),
  "AWS::RDS::DBCluster": fragment(
    "rds/home",
    "database:id=",
    token,
    ";is-cluster=true",
  ),
  "AWS::Lambda::Function": fragment(
    "lambda/home",
    "/functions/",
    /^[\w-]{1,64}$/,
  ),
  "AWS::DynamoDB::Table": fragment("dynamodbv2/home", "table?name=", token),
  "AWS::S3::Bucket": ({ id }, inv) =>
    /^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(id) && !id.includes("..")
      ? "https://s3.console.aws.amazon.com/s3/buckets/" +
        encode(id) +
        "?region=" +
        inv.region
      : undefined,
  "AWS::IAM::User": globalRoute(
    "iam/home#/users/details/",
    /^[\w+=,@-][\w+=,.@-]*$/,
  ),
  "AWS::IAM::Role": globalRoute(
    "iam/home#/roles/details/",
    /^[\w+=,@-][\w+=,.@-]*$/,
  ),
  "AWS::CloudFront::Distribution": globalRoute(
    "cloudfront/v4/home#/distributions/",
    /^[A-Z0-9]+$/,
  ),
  "AWS::Route53::HostedZone": ({ id }) => {
    const zone = id.replace(/^\/hostedzone\//, "");
    if (/^Z[A-Z0-9]+$/.test(zone))
      return (
        "https://console.aws.amazon.com/route53/v2/hostedzones#ListRecordSets/" +
        encode(zone)
      );
  },
  "AWS::EFS::FileSystem": fragment("efs/home", "/file-systems/", ec2Id("fs")),
  "AWS::EKS::Cluster": fragment("eks/home", "/clusters/"),
  "AWS::ECS::Cluster": ({ id }, inv) => {
    const prefix =
      "arn:aws:ecs:" + inv.region + ":" + inv.account + ":cluster/";
    const name = id.slice(prefix.length);
    if (id.startsWith(prefix) && token.test(name))
      return regional("ecs/v2/clusters/" + encode(name), "", inv.region);
  },
  "AWS::ECS::Service": ({ id, parent }, inv) => {
    const prefix = "arn:aws:ecs:" + inv.region + ":" + inv.account + ":";
    if (
      !id.startsWith(prefix + "service/") ||
      !parent?.startsWith(prefix + "cluster/")
    )
      return;
    const cluster = parent.slice(prefix.length + 8);
    const names = id.slice(prefix.length + 8).split("/");
    if (
      !token.test(cluster) ||
      !names.every((n) => token.test(n)) ||
      names.length > 2 ||
      (names.length === 2 && cluster !== names[0])
    )
      return;
    return regional(
      "ecs/v2/clusters/" +
        encode(cluster) +
        "/services/" +
        encode(names.at(-1)!),
      "",
      inv.region,
    );
  },
  "AWS::SNS::Topic": arnRoute(
    "sns",
    /^[\w-]+(?:\.fifo)?$/,
    "sns/v3/home",
    "/topic/",
  ),
  "AWS::SQS::Queue": ({ id }, inv) => {
    const prefix =
      "https://sqs." + inv.region + ".amazonaws.com/" + inv.account + "/";
    if (
      id.startsWith(prefix) &&
      /^[\w-]+(?:\.fifo)?$/.test(id.slice(prefix.length))
    )
      return regional("sqs/v3/home", "/queues/" + encode(id), inv.region);
  },
  "AWS::Logs::LogGroup": ({ id }, inv) => {
    if (/^[A-Za-z0-9._/#-]+$/.test(id) && id !== "." && id !== "..")
      return regional(
        "cloudwatch/home",
        "logsV2:log-groups/log-group/" +
          encode(encode(id)).replaceAll("%", "$"),
        inv.region,
      );
  },
  "AWS::CloudWatch::Alarm": fragment(
    "cloudwatch/home",
    "alarmsV2:alarm/",
    token,
  ),
  "AWS::CloudWatch::CompositeAlarm": fragment(
    "cloudwatch/home",
    "alarmsV2:alarm/",
    token,
  ),
  "AWS::CloudWatch::Dashboard": fragment(
    "cloudwatch/home",
    "dashboards/dashboard/",
  ),
  "AWS::StepFunctions::StateMachine": arnRoute(
    "states",
    /^stateMachine:[\w.-]+$/,
    "states/home",
    "/statemachines/view/",
  ),
  "AWS::OpenSearchService::Domain": fragment(
    "aos/home",
    "/opensearch/domains/",
    /^[a-z][a-z0-9-]{2,27}$/,
  ),
  "AWS::SSM::Parameter": ({ id }, inv) => {
    const parts = id.replace(/^\//, "").split("/");
    if (parts.every((name) => token.test(name)))
      return regional(
        "systems-manager/parameters/" +
          parts.map(encode).join("/") +
          "/description",
        "",
        inv.region,
      );
  },
  "AWS::SSM::Document": ({ id }, inv) =>
    token.test(id)
      ? regional(
          "systems-manager/documents/" + encode(id) + "/description",
          "",
          inv.region,
        )
      : undefined,
};

export const consoleTypes = Object.keys(routes);
const physical = (type: string, id: string) => JSON.stringify([type, id]);
export function consoleIndex(graph: Graph, target?: Target) {
  const inv = liveInventory(graph, target);
  const items = new Map<string, Item | null>();
  const claims = new Set<string>();
  if (inv) {
    for (const item of inv.items) {
      const key = physical(item.type, item.id);
      items.set(key, items.has(key) ? null : item);
    }
    for (const row of graph.comparison ?? []) {
      const type = graph.nodes[row.node]?.type;
      for (const x of row.instances ?? [row]) {
        if (!x.id || (x.status !== "present" && x.status !== "changed"))
          continue;
        const key = physical(type, x.id);
        if (claims.has(key)) items.set(key, null);
        claims.add(key);
      }
    }
  }
  return (type: string, result: Evidence) => {
    const { id, status, via } = result;
    if (
      !inv ||
      !/^(?:af|ap|ca|eu|il|me|mx|sa|us)-(?:north|south|east|west|central|northeast|southeast|northwest|southwest)-[1-9]\d?$/.test(
        inv.region,
      ) ||
      inv.coverage?.[type] !== "complete" ||
      !Object.hasOwn(routes, type) ||
      (status !== "present" && status !== "changed") ||
      !via ||
      !["manual", "name", "stack", "plan"].includes(via) ||
      typeof id !== "string" ||
      !id ||
      id.length > 2048 ||
      /[\u0000-\u001f\u007f]/u.test(id)
    )
      return;
    const key = physical(type, id);
    const item = items.get(key);
    if (!item || !claims.has(key)) return;
    if (item.arn !== undefined) {
      if (typeof item.arn !== "string") return;
      const [arn, partition, , region, account] = item.arn.split(":");
      if (
        arn !== "arn" ||
        partition !== "aws" ||
        region === undefined ||
        account === undefined ||
        (region && region !== inv.region) ||
        (account && account !== inv.account)
      )
        return;
    }
    return routes[type](item, inv);
  };
}
