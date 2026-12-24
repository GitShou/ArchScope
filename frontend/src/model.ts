import type { Schema } from "./cloudformation";
import type { Application } from "./sourceAnalysis";

export type Annotation = { label: string; note: string };
type NodeData = {
  instance_count?: number;
  tf_instances?: { id: string; index: number }[];
  tf_block?: string;
  schedule_state?: string;
  schedule_expression?: string;
  framework?: string;
  stack_id?: string;
  bootstrap?: { operations: string[]; line?: number };
  manualGroup?: string;
  manualOrigin?: "External" | "Manual";
  repository?: string;
  annotation?: Annotation;
  id: string;
  logical_id: string;
  type: string;
  source: { template: string; line?: number };
  state?: string;
  expected?: Record<string, string>;
};
export type Link = {
  kind?: string;
  editKey?: string;
  parts?: Link[];
  sourceLocation?: string;
  a: string;
  b: string;
  label: string;
  evidence?: string;
  conditional?: boolean;
  inferred?: boolean;
  src?: string;
};
import type { Network } from "./network";
import type { Investigation, ModelStats, Proposal } from "./investigation";
export type Graph = {
  application?: Application;
  network?: Network;
  metadata?: { repository_roles?: Record<string, string[]>; partial?: boolean };
  unmappedEdges?: number;
  cfn?: Schema;
  nested_templates?: Record<string, string>;
  stackGroups?: boolean;
  references?: Record<
    string,
    {
      source?: { template: string; line?: number };
      source_entity: string;
      path: string;
      status: string;
      resolved_target_ids: string[];
    }
  >;
  targets?: {
    account: string;
    region: string;
    inventory?: Graph["inventory"];
    comparison?: Graph["comparison"];
    error?: string;
  }[];
  inventory?: {
    account: string;
    region: string;
    source?: string;
    timestamp?: string;
    cached?: boolean;
    calls: number;
    coverage?: Record<string, string>;
    failures?: { type: string; api: string; reason: string }[];
    relations?: {
      source_type: string;
      source_id: string;
      relation: string;
      target_type: string;
      target_id: string;
    }[];
    registrations?: { group: string; instance: string; port?: number }[];
    unmanaged_candidates?: { type: string; id: string }[];
    items: {
      id: string;
      type: string;
      arn?: string;
      parent?: string;
      properties: Record<string, unknown>;
    }[];
  };
  investigation?: Investigation;
  operation_summary?: Record<string, number>;
  ai_usage?: {
    models?: ModelStats[];
    provider?: string;
    model?: string;
    api_attempts: number;
    cache_hit?: boolean;
    estimated_usd?: string;
    usage_unknown?: boolean;
    reserved_usd?: string;
    input_tokens?: number;
    output_tokens?: number;
    mode: string;
  };
  inferred?: Proposal[];
  comparison?: {
    via?: string;
    candidates?: string[];
    instances?: {
      tf_instance_id?: string;
      via?: string;
      candidates?: string[];
      id?: string;
      status: string;
      changes: Record<string, { design: string; actual: string }>;
    }[];
    id?: string;
    node: string;
    status: string;
    changes: Record<string, { design: string; actual: string }>;
  }[];
  nodes: Record<string, NodeData>;
  edges: {
    operation?: string;
    rule_id?: string;
    via?: string[];
    reference?: string;
    tf_pairs?: { from: string; to: string }[];
    evidence_sites?: { node: string; template: string; line?: number }[];
    source_id: string;
    target_id: string;
    kind: string;
    status: string;
  }[];
  code_operations: {
    from: string;
    to: string;
    operation: string;
    source: { file: string; operation_line: number };
  }[];
  diagnostics: { code: string; scope?: string }[];
};
