import type { Schema } from "./cloudformation";

export type Annotation = { label: string; note: string };
type NodeData = {
  instance_count?: number;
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
export type Graph = {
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
    cached?: boolean;
    calls: number;
    unmanaged_candidates?: { type: string; id: string }[];
    items: { id: string; type: string; properties: Record<string, unknown> }[];
  };
  investigation?: {
    reason: string;
    intent: string[];
    history: {
      round: number;
      node: string;
      action: string;
      result: Record<string, unknown>;
    }[];
  };
  operation_summary?: Record<string, number>;
  ai_usage?: {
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
  inferred?: {
    review_edge?: string;
    decision?: "approved" | "rejected" | "pending";
    from: string;
    to: string;
    operation: string;
    file: string;
    line: number;
  }[];
  comparison?: {
    via?: string;
    candidates?: string[];
    instances?: {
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
