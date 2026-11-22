/* Generated from contracts/studio-api.schema.json. Do not edit by hand. */

/**
 * 与服务端 PAID_PLANNERS 一一对应
 */
export type PaidAction = 'asset-image' | 'shot-video' | 'segment-video' | 'tts' | 'asset-prompts-batch';

export interface StudioApiContracts {
  pipelineManifest: PipelineManifest;
  episodeContract: EpisodeContract;
  runStateResponse: RunStateWireResponse;
  paidPreview: PaidPreview;
}
export interface PipelineManifest {
  ok: boolean;
  spec_version: string;
  stage_order: string[];
  gates: string[];
  stages: StageSpec[];
  locks: LockValue[];
  blocking_locks: string[];
  numbers: PipelineNumbers;
  styles: StyleModel;
  slots: SlotSpecEntry[];
  slot_placeholder: string;
  runs: {
    [k: string]: string;
  };
  read_slices: string[];
}
export interface StageSpec {
  key: string;
  no: string;
  title: string;
  kind: 'command' | 'authoring';
  do: string;
  commands: string[];
  inputs_hard: string[];
  inputs_soft: string[];
  produces: string[];
  gates: string[];
  read_key: string[];
}
export interface LockValue {
  key: string;
  label: string;
  required: boolean;
  fixed?: string;
  choices?: string[];
  ask: string;
  value: string;
  status: string;
  reason: string;
}
export interface PipelineNumbers {
  ep_seconds: number;
  /**
   * @minItems 2
   * @maxItems 2
   */
  shot_total_seconds: [number, number];
  shot_min: number;
  /**
   * @minItems 2
   * @maxItems 2
   */
  shot_seconds: [number, number];
  /**
   * @minItems 2
   * @maxItems 2
   */
  segment_seconds: [number, number];
  /**
   * @minItems 2
   * @maxItems 2
   */
  segment_shots: [number, number];
  /**
   * @minItems 2
   * @maxItems 2
   */
  speech_chars: [number, number];
  speech_rate: number;
  speech_min_ratio: number;
  speech_max_ratio: number;
}
export interface StyleModel {
  source: string;
  cards: StyleCard[];
  groups: StyleGroup[];
  base_to_card: {
    [k: string]: string;
  };
  migration: {
    [k: string]: {
      card: string;
      group: string;
    };
  };
}
export interface StyleCard {
  code: string;
  name: string;
  base: string;
  prototype: string;
  combat: string;
  vfx: string;
  slots: StringMap;
  h3_opening: string;
  asset_core_zh: string;
  asset_sentence: string;
  asset_template: string;
}
export interface StringMap {
  [k: string]: string;
}
export interface StyleGroup {
  code: string;
  card: string;
  label: string;
  genre: string;
  combat: string;
  baseline: boolean;
  slots: StringMap;
  h3_opening: string;
  asset_prompts: {
    character: string;
    scene: string;
    prop: string;
  };
}
export interface SlotSpecEntry {
  key: string;
  required: boolean;
  label: string;
  hint: string;
  budget: number | null;
  options: string[];
}
export interface EpisodeContract {
  ok: boolean;
  project: string;
  episode: number;
  meta: UnknownObject;
  title: string;
  style: {
    lock: StyleLockState;
    style: string;
  };
  locks: LockValue[];
  blocking_locks: string[];
  artifacts: EpisodeArtifacts;
  stages: StageState[];
  current_stage: string | null;
  stats: EpisodeContractStats;
  model: EpisodeModelView;
  numbers: PipelineNumbers;
  gates?: EpisodeGateResponse;
}
export interface UnknownObject {
  [k: string]: unknown;
}
export interface StyleLockState {
  base: string;
  card: string;
  style_block: string;
  asset_sentence: string;
  ok: boolean;
}
export interface EpisodeArtifacts {
  script: string;
  script_exists: boolean;
  fidelity: string;
  fidelity_exists: boolean;
  model: string;
  model_exists: boolean;
  model_lock: string;
  model_lock_exists: boolean;
  prompts: string;
  prompts_exists: boolean;
  package: string;
  package_exists: boolean;
  style_lock: string;
  style_lock_exists: boolean;
  wiring: string;
  wiring_exists: boolean;
  ledger: string;
  ledger_exists: boolean;
}
export interface StageState {
  key: string;
  no: string;
  title: string;
  kind: string;
  do: string;
  status: 'done' | 'ready' | 'blocked' | 'stale';
  reason: string;
  missing: string[];
  commands: string[];
  produces: string[];
  gates: string[];
}
export interface EpisodeContractStats {
  title?: string;
  shots_count: number;
  dialogue_chars: number;
  script_chars: number;
  duration_seconds: number;
  scenes: number;
  hooks: number;
  speech_seconds?: number;
  dialogue_ratio?: number;
  dialogue_budget: DialogueBudget;
  is_dialogue_valid: boolean;
}
export interface DialogueBudget {
  min: number;
  max: number;
}
export interface EpisodeModelView {
  exists: boolean;
  error: string;
  segments: UnknownObject[];
  shots: ModelShotStatus[];
  missing: string[];
  missing_total: number;
  compiled?: boolean;
  episode?: number;
}
export interface ModelShotStatus {
  no: number | string;
  filled: number;
  required: number;
  gaps: string[];
  subject: string;
}
export interface EpisodeGateResponse {
  version: string;
  tool: string;
  generated_at: string;
  project: string;
  episode: number;
  profile?: string;
  source?: string;
  status?: string;
  blocking?: boolean;
  input_hash?: string;
  summary: EpisodeGateSummary;
  diagnostics: GateDiagnostic[];
  coverage: EpisodeGateCoverage;
  ok: boolean;
  gates: EpisodeGateStatus[];
}
export interface EpisodeGateSummary {
  FAIL: number;
  WARN: number;
  WAIVED: number;
  SKIPPED: number;
  total: number;
}
export interface GateDiagnostic {
  gate: string;
  level: 'FAIL' | 'WARN' | 'WAIVED' | 'SKIPPED';
  code: string;
  message: string;
  hint?: string;
  id?: string;
  location?: GateDiagnosticLocation;
}
export interface GateDiagnosticLocation {
  episode?: number | null;
  segment?: number | null;
  shot?: number | null;
  file?: string | null;
  line?: number | null;
  block?: number | null;
}
export interface EpisodeGateCoverage {
  [k: string]: 'executed' | 'skipped' | 'excluded' | 'deferred';
}
export interface EpisodeGateStatus {
  gate: string;
  status: string;
  fail: number;
  warn: number;
  waived: number;
  skipped: number;
  passed: boolean;
}
export interface RunStateWireResponse {
  ok: boolean;
  project: string;
  state: RunStateWire;
}
export interface RunStateWire {
  project_id?: string;
  is_running?: boolean;
  agent_source?: string;
  action?: string;
  stage?: string;
  current_step?: string;
  progress_percent?: number;
  updated_at?: number;
  running?: boolean;
  agent?: string;
  step?: string;
  progress?: number;
}
/**
 * /api/paid/preview 的单条与整批响应共用此形状：整批只有 ok/action/cost/drama 加 batch 计数，逐条工单在 previews 里
 */
export interface PaidPreview {
  ok?: boolean;
  action?: PaidAction;
  params?: UnknownObject;
  problems?: PaidProblem[];
  work_order?: PaidWorkOrder;
  cost?: PaidCost;
  confirm_token?: string;
  token_expires_at?: number;
  token_ttl_sec?: number;
  batch?: boolean;
  count?: number;
  blocked_count?: number;
  previews?: PaidPreview[];
  drama?: string;
  error?: string;
}
export interface PaidProblem {
  code: string;
  message: string;
  fix: string;
}
export interface PaidWorkOrder {
  kind?: string;
  unit?: string;
  count?: number;
  items?: UnknownObject[];
}
export interface PaidCost {
  /**
   * 按 token 计费的动作为 null：不编造单价
   */
  estimated_cny?: number | null;
  basis?: string;
}
