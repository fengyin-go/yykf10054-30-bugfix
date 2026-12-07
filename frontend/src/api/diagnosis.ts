/** 诊断证据链接口封装。 */
import { request } from './client'
import type {
  CaseSummary,
  DiagnosisActionResult,
  DiagnosisCase,
  DiagnosisResult,
  SourceInput,
} from '@/data/diagnosis'

async function readJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  if (!response.ok) {
    let detail = `接口返回 ${response.status}`
    try {
      const body = await response.json()
      if (body?.detail) detail = String(body.detail)
    } catch {
      /* 忽略非 JSON 错误体 */
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

export function analyzeSources(sources: SourceInput[]): Promise<DiagnosisResult> {
  return readJson<DiagnosisResult>('/api/diagnosis/analyze', {
    method: 'POST',
    body: JSON.stringify({ sources }),
  })
}

export function listCases(): Promise<{ items: CaseSummary[]; total: number }> {
  return readJson('/api/diagnosis/cases')
}

export function getCase(code: string): Promise<DiagnosisCase> {
  return readJson<DiagnosisCase>(`/api/diagnosis/cases/${encodeURIComponent(code)}`)
}

export function addCaseSource(
  code: string,
  source: SourceInput,
): Promise<DiagnosisActionResult> {
  return readJson<DiagnosisActionResult>(
    `/api/diagnosis/cases/${encodeURIComponent(code)}/sources`,
    { method: 'POST', body: JSON.stringify(source) },
  )
}

export function signReview(
  reviewId: number,
  payload: {
    signer: string
    opinion: string
    checked_findings: string[]
    snapshot_id?: string
  },
): Promise<DiagnosisActionResult> {
  return readJson<DiagnosisActionResult>(
    `/api/diagnosis/reviews/${reviewId}/sign`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
}

export function requestRecheck(
  code: string,
  payload: { reason: string; requested_by: string },
): Promise<DiagnosisActionResult> {
  return readJson<DiagnosisActionResult>(
    `/api/diagnosis/cases/${encodeURIComponent(code)}/recheck`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
}

export function resetScenario(): Promise<DiagnosisActionResult> {
  return readJson<DiagnosisActionResult>('/api/diagnosis/scenario/reset', { method: 'POST' })
}
