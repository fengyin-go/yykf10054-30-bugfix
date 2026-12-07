/** 诊断证据链相关类型：与后端 app/diagnosis 的 JSON 契约保持一致。 */

export type SymptomPolarity = 'confirmed' | 'denied'

export interface SymptomFinding {
  finding_id: string
  source_id: string
  source_name: string
  source_seq: number
  sentence_index: number
  /** 症状实际所在的原句/小句原文，是来源文本的真实子串。 */
  sentence: string
  char_start: number
  char_end: number
  symptom: string
  category: string
  polarity: SymptomPolarity
  negation_cue: string | null
  negation_position: 'before' | 'after' | null
  /** 只有 confirmed 才为 true；被否认症状永不参与计分。 */
  contributes: boolean
}

export interface SourceRecord {
  source_id: string
  name: string
  text: string
  received_at?: string
  seq?: number
}

export interface SourceAnalysis extends SourceRecord {
  findings: SymptomFinding[]
  confirmed_count: number
  denied_count: number
}

export interface CategoryBreakdown {
  category: string
  confirmed: number
  denied: number
  contribution_finding_ids: string[]
  denied_finding_ids: string[]
}

export interface DiagnosisResult {
  category: string
  confidence: number
  basis: 'confirmed_symptoms' | 'denied_only' | 'no_keyword' | string
  reason: string
  sources: SourceAnalysis[]
  findings: SymptomFinding[]
  breakdown: CategoryBreakdown[]
  confirmed_count: number
  denied_count: number
  evidence_hash: string
  analyzed_at: string
}

export interface EvidenceSnapshot {
  snapshot_id: string
  version: number
  purpose: string
  source_ids: string[]
  evidence_hash: string
  category: string
  confidence: number
  reason: string
  finding_ids: string[]
  findings: SymptomFinding[]
  created_at: string
}

export interface SignReceipt {
  receipt_no: string
  review_id: number
  review_no: string
  round: number
  event_code: string
  signer: string
  opinion: string
  snapshot_id: string
  evidence_hash: string
  conclusion_category: string
  conclusion_confidence: number
  conclusion: string
  adopted_source_ids: string[]
  adopted_sources: SourceRecord[]
  adopted_findings: SymptomFinding[]
  checked_findings: string[]
  signed_at: string
  immutable: boolean
}

export interface RecheckBasis {
  reason: string
  new_source_ids: string[]
  based_on_receipt?: string
}

export interface ReviewRound {
  review_id: number
  review_no: string
  round: number
  status: string
  signer?: string | null
  opinion?: string | null
  receipt?: SignReceipt | null
  snapshot_id?: string | null
  basis?: RecheckBasis | null
  created_at: string
  signed_at?: string
}

export interface TimelineEvent {
  at: string
  type: string
  detail: string
  actor?: string
  [key: string]: unknown
}

export interface DiagnosisCase {
  code: string
  title: string
  device_code: string
  device_name: string
  created_at: string
  updated_at: string
  sources: SourceRecord[]
  current: DiagnosisResult
  snapshots: EvidenceSnapshot[]
  timeline: TimelineEvent[]
  review_rounds: ReviewRound[]
  review_seq: number
  prediction_id: number | null
  prediction_no: string | null
}

export interface CaseSummary {
  code: string
  title: string
  device_code: string
  device_name: string
  updated_at: string
  category: string
  confidence: number
  source_count: number
  round_count: number
  signed_count: number
}

export interface SourceInput {
  source_id?: string
  name?: string
  text: string
  received_at?: string
}

export interface DiagnosisActionResult<T = Record<string, unknown>> {
  ok: boolean
  message: string
  case?: DiagnosisCase
  review?: import('./types').EntryRow
  receipt?: SignReceipt
  [key: string]: unknown
}

/** 挂在通用列表行上的证据链扩展字段。 */
export interface LinkedRow {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: unknown
  event_id?: string
  round?: number
  diagnosis?: {
    category: string
    confidence: number
    basis: string
    reason: string
    evidence_hash: string
    snapshot_id: string
    source_ids: string[]
    analyzed_at: string
  }
  receipt?: SignReceipt
  classification_history?: Array<Record<string, unknown>>
  recheck_basis?: RecheckBasis
}
