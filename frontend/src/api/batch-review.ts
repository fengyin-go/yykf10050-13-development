/** 批量送审专用接口与领域类型：批次、合同、页面版本、段落身份和条款回执。 */
import { request } from './client'

export type ReceiptStatus = 'pending' | 'registered' | string

export interface BatchParagraph {
  id: number
  paragraph_key: string
  paragraph_no: number
  text: string
  classification: string
  version: string
  page_no: number
  page_key: string
  identity_uid: string
  clause_no: string
  clause_id: number | null
  receipt_status: ReceiptStatus
  receipt: Record<string, unknown>
  receipt_source: string
  registered_at: string | null
  confirmed_at: string | null
}

export interface BatchPage {
  id: number
  page_no: number
  page_key: string
  version: string
  kind: string
  source_page_key: string
  content_hash: string
  content: string
  occurrence_no: number
  is_duplicate: number
  duplicate_of_page_id: number | null
  corrects_page_id: number | null
  status: string
  created_at: string
  paragraphs?: BatchParagraph[]
}

export interface VersionReceipt {
  version: string
  paragraph_total: number
  receipt_count: number
  clause_nos: string[]
  clause_ids: number[]
}

export interface BatchContract {
  id: number
  contract_key: string
  contract_no: string
  contract_name: string
  status: string
  readiness: 'ready' | 'waiting_pages' | 'registering' | string
  status_label: string
  evaluable: boolean
  expected_pages: number[]
  missing_pages: number[]
  accepted_pages: BatchPage[]
  duplicate_pages: BatchPage[]
  pages: BatchPage[]
  duplicate_count: number
  paragraphs: BatchParagraph[]
  paragraph_total: number
  registered_count: number
  receipt_count: number
  unacknowledged_count: number
  version_receipts: VersionReceipt[]
}

export interface RecoveredTask {
  task_id: number
  paragraph_key: string
  contract_id: number
  clause_id: number
  clause_no: string
  identity_uid: string
}

export interface BatchSnapshot {
  id: number
  batch_key: string
  idempotency_key: string
  payload_hash: string
  title: string
  source: string
  operator: string
  status: string
  overall_status: string
  created_at: string
  updated_at: string
  contract_count: number
  ready_contract_count: number
  waiting_contract_count: number
  duplicate_page_count: number
  paragraph_total: number
  receipt_count: number
  unacknowledged_count: number
  contracts: BatchContract[]
  replayed?: boolean
  message?: string
  recovered_tasks?: RecoveredTask[]
}

export interface ParagraphInput {
  paragraph_key: string
  text: string
  classification?: string
  paragraph_no?: number
}

export interface PageInput {
  page_no: number
  page_key?: string
  source_page_key?: string
  version?: string
  kind?: string
  content?: string
  content_hash?: string
  previous_version?: string
  paragraphs: ParagraphInput[]
}

export interface ContractInput {
  contract_key: string
  contract_no: string
  contract_name: string
  expected_page_numbers?: number[]
  expected_page_count?: number
  pages: PageInput[]
}

export interface BatchSubmitPayload {
  batch_key?: string
  idempotency_key?: string
  title?: string
  source?: string
  operator?: string
  auto_process?: boolean
  contracts: ContractInput[]
}

export interface DemoScenario {
  ok: boolean
  initial: BatchSubmitPayload
  recovery: BatchSubmitPayload
  b_supplement: { pages: PageInput[] }
  a_correction: PageInput
}

export interface ProcessStep {
  task_id: number
  created?: boolean
  clause?: Record<string, unknown>
  receipt?: Record<string, unknown>
  clause_status?: string
  confirmation_message?: string
}

export interface BatchEnvelope {
  ok: boolean
  message?: string
  batch?: BatchSnapshot
  items?: BatchSnapshot[]
  total?: number
  steps?: ProcessStep[]
  skipped?: Array<{ contract_key: string; reason: string }>
  recovered_tasks?: RecoveredTask[]
  before_missing_pages?: number[]
  missing_pages?: number[]
  corrected_version?: string
  previous_version?: string
  original_page_id?: number | null
  added_paragraphs?: number
  duplicate_pages?: unknown[]
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text()
  const data = text ? (JSON.parse(text) as unknown) : {}
  if (!response.ok) {
    const detail = (data as { detail?: string | unknown[] }).detail
    const message = typeof detail === 'string' ? detail : `接口返回 ${response.status}`
    throw new Error(message)
  }
  return data as T
}

function get<T>(path: string): Promise<T> {
  return request(path).then((response) => readJson<T>(response))
}

function post<T>(path: string, body?: unknown): Promise<T> {
  return request(path, {
    method: 'POST',
    body: body === undefined ? undefined : JSON.stringify(body),
  }).then((response) => readJson<T>(response))
}

export function listBatchReviews(): Promise<BatchEnvelope> {
  return get<BatchEnvelope>('/api/batch-review/batches')
}

export function getBatchReview(batchKey: string): Promise<BatchEnvelope> {
  return get<BatchEnvelope>(`/api/batch-review/batches/${encodeURIComponent(batchKey)}`)
}

export function getDemoScenario(): Promise<DemoScenario> {
  return get<DemoScenario>('/api/batch-review/demo-scenario')
}

export function submitBatchReview(payload: BatchSubmitPayload): Promise<BatchEnvelope> {
  return post<BatchEnvelope>('/api/batch-review/batches', payload)
}

export function recoverBatchReview(batchKey: string): Promise<BatchEnvelope> {
  return post<BatchEnvelope>(`/api/batch-review/batches/${encodeURIComponent(batchKey)}/recover`)
}

export function replayBatchReview(batchKey: string): Promise<BatchEnvelope> {
  return post<BatchEnvelope>(`/api/batch-review/batches/${encodeURIComponent(batchKey)}/replay`)
}

export function processBatchReview(
  batchKey: string,
  payload: { contract_keys?: string[] | null; mode: 'next' | 'all'; confirm?: boolean; operator?: string },
): Promise<BatchEnvelope> {
  return post<BatchEnvelope>(`/api/batch-review/batches/${encodeURIComponent(batchKey)}/process`, payload)
}

export function supplementBatchContract(
  batchKey: string,
  contractKey: string,
  payload: { pages: PageInput[]; operator?: string; auto_process?: boolean },
): Promise<BatchEnvelope> {
  return post<BatchEnvelope>(
    `/api/batch-review/batches/${encodeURIComponent(batchKey)}/contracts/${encodeURIComponent(contractKey)}/supplements`,
    payload,
  )
}

export function correctBatchPage(
  batchKey: string,
  contractKey: string,
  page: PageInput,
  payload: { operator?: string; auto_process?: boolean } = {},
): Promise<BatchEnvelope> {
  return post<BatchEnvelope>(
    `/api/batch-review/batches/${encodeURIComponent(batchKey)}/contracts/${encodeURIComponent(contractKey)}/corrections`,
    { ...page, ...payload },
  )
}
