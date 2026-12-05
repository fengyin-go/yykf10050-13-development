<template>
  <section class="batch-review-page" data-testid="batch-review-page">
    <header class="page-head">
      <div>
        <h2>批量送审</h2>
        <p class="page-desc">
          按批次、合同、原件版本和段落身份逐条办理：完整合同直接进入条款抽取，缺页合同只暂缓自身，重复来源幂等去重，更正版本与原件回执分别留存。
        </p>
      </div>
      <div class="page-actions">
        <RouterLink class="btn" to="/batch-ledger" data-testid="batch-ledger-link">批次台账</RouterLink>
        <button class="btn" type="button" data-testid="batch-refresh" :disabled="loading" @click="loadBatches()">刷新</button>
        <button class="btn primary" type="button" data-testid="batch-open-create" @click="openCreate">
          新建批量送审
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">送审批次</span>
        <strong class="stat-value">{{ batches.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">合同就绪</span>
        <strong class="stat-value">{{ globalStats.ready }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待续交合同</span>
        <strong class="stat-value warn-value">{{ globalStats.waiting }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">重复页</span>
        <strong class="stat-value">{{ globalStats.duplicates }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">条款回执</span>
        <strong class="stat-value">{{ globalStats.receipts }}/{{ globalStats.paragraphs }}</strong>
      </article>
    </div>

    <p v-if="errorMessage" class="alert error" data-testid="batch-error">{{ errorMessage }}</p>
    <p v-else-if="successMessage" class="alert success" data-testid="batch-message">{{ successMessage }}</p>

    <div class="batch-layout">
      <aside class="batch-list" aria-label="批次列表">
        <button
          v-for="item in batches"
          :key="item.id"
          type="button"
          class="batch-item"
          :class="{ active: item.batch_key === selectedKey }"
          :data-testid="`batch-item-${item.batch_key}`"
          @click="selectBatch(item.batch_key)"
        >
          <strong>{{ item.batch_key }}</strong>
          <span class="batch-overall">{{ item.overall_status }}</span>
          <small>
            合同 {{ item.contract_count }} · 回执 {{ item.receipt_count }}/{{ item.paragraph_total }}
            · 重复页 {{ item.duplicate_page_count }}
          </small>
        </button>
        <p v-if="!loading && !batches.length" class="empty-state">
          暂无送审批次。点击“新建批量送审”，可直接载入甲、乙、丙验收材料。
        </p>
        <p v-if="loading" class="empty-state">正在读取批次…</p>
      </aside>

      <main v-if="batch" class="batch-detail" :data-testid="`batch-detail-${batch.batch_key}`">
        <div class="detail-head">
          <div>
            <h3>{{ batch.title || batch.batch_key }}</h3>
            <p class="detail-sub">
              <code>{{ batch.batch_key }}</code>
              <span class="badge neutral">{{ batch.overall_status }}</span>
              <span class="muted">受理时间 {{ formatTime(batch.created_at) }}</span>
            </p>
          </div>
          <div class="detail-actions">
            <button class="btn" type="button" data-testid="recover-batch" :disabled="busyKey === 'recover'" @click="recoverBatch">
              {{ busyKey === 'recover' ? '恢复中…' : '恢复条款回执' }}
            </button>
            <button class="btn" type="button" data-testid="replay-batch" :disabled="busyKey === 'replay'" @click="replayBatch">
              {{ busyKey === 'replay' ? '重放中…' : '重放原批次' }}
            </button>
          </div>
        </div>

        <div class="selection-bar" data-testid="contract-selection-bar">
          <label class="select-all">
            <input type="checkbox" :checked="allEvaluableSelected" @change="toggleSelectAll" />
            全选可评估合同
          </label>
          <label class="confirm-check">
            <input v-model="confirmAfterRegister" type="checkbox" data-testid="confirm-after-register" />
            登记后执行条款确认
          </label>
          <span>已选 <strong>{{ selectedContractKeys.length }}</strong> 个合同（缺页合同不可选）</span>
          <button
            class="btn"
            type="button"
            data-testid="process-selected-next"
            :disabled="Boolean(busyKey) || !selectedContractKeys.length"
            @click="processSelected('next')"
          >
            多选逐条推进
          </button>
          <button
            class="btn primary"
            type="button"
            data-testid="process-selected-all"
            :disabled="Boolean(busyKey) || !selectedContractKeys.length"
            @click="processSelected('all')"
          >
            登记所选全部段落
          </button>
        </div>

        <article
          v-for="contractRow in batch.contracts"
          :key="contractRow.contract_key"
          class="contract-card"
          :data-testid="`contract-${contractRow.contract_key}`"
          :data-readiness="contractRow.readiness"
        >
          <header class="contract-head">
            <label class="contract-check">
              <input
                v-model="selectionMap[batch.batch_key][contractRow.contract_key]"
                type="checkbox"
                :disabled="!contractRow.evaluable"
                :data-testid="`select-contract-${contractRow.contract_key}`"
              />
            </label>
            <div class="contract-title">
              <h4>{{ contractRow.contract_name }}</h4>
              <span>{{ contractRow.contract_no }} · 合同标识 {{ contractRow.contract_key }}</span>
            </div>
            <span class="badge" :class="`badge-${contractRow.readiness}`" data-testid="contract-status">
              {{ contractRow.status_label }}
            </span>
          </header>

          <div class="contract-meta">
            <span>应到页码：{{ contractRow.expected_pages.join('、') || '—' }}</span>
            <span v-if="contractRow.missing_pages.length" class="warn-text" data-testid="missing-pages">
              待续交：第 {{ contractRow.missing_pages.join('、') }} 页
            </span>
            <span>条款回执：{{ contractRow.registered_count }}/{{ contractRow.paragraph_total }}</span>
            <span v-if="contractRow.duplicate_count" class="duplicate-text">
              去重重复页：{{ contractRow.duplicate_count }}
            </span>
          </div>

          <div class="contract-actions">
            <button
              class="btn small"
              type="button"
              :data-testid="`advance-${contractRow.contract_key}`"
              :disabled="Boolean(busyKey)"
              @click="processOneContract(contractRow, 'next')"
            >推进下一段</button>
            <button
              class="btn small primary"
              type="button"
              :data-testid="`process-contract-${contractRow.contract_key}`"
              :disabled="Boolean(busyKey) || contractRow.readiness === 'waiting_pages'"
              @click="processOneContract(contractRow, 'all')"
            >全部登记确认</button>
            <button
              class="btn small"
              type="button"
              :data-testid="`supplement-${contractRow.contract_key}`"
              @click="openSupplement(contractRow)"
            >补交页面</button>
            <button
              class="btn small ghost"
              type="button"
              :data-testid="`correct-${contractRow.contract_key}`"
              @click="openCorrection(contractRow)"
            >更正页面版本</button>
          </div>

          <div v-if="contractRow.version_receipts.length" class="version-row" data-testid="version-receipts">
            <div v-for="version in contractRow.version_receipts" :key="version.version" class="version-chip">
              <span class="version-name">{{ version.version }}</span>
              <span>回执 {{ version.receipt_count }}/{{ version.paragraph_total }}</span>
              <span v-for="clauseNo in version.clause_nos" :key="clauseNo" class="clause-no-chip">{{ clauseNo }}</span>
            </div>
          </div>

          <div class="pages-grid">
            <section
              v-for="page in contractRow.accepted_pages"
              :key="page.id"
              class="page-card"
              :data-testid="`page-${contractRow.contract_key}-${page.page_key}-${page.version}`"
            >
              <h5>
                第 {{ page.page_no }} 页 · {{ page.page_key }} · {{ page.version }}
                <span class="page-kind">{{ page.kind }}</span>
              </h5>
              <p class="page-content">{{ page.content || '（页面正文由段落组成）' }}</p>
              <div
                v-for="paragraph in page.paragraphs ?? []"
                :key="paragraph.id"
                class="paragraph-row"
                :data-testid="`paragraph-${paragraph.id}`"
              >
                <div class="paragraph-head">
                  <span class="paragraph-key">{{ paragraph.paragraph_key }}</span>
                  <span class="class-tag">{{ paragraph.classification }}</span>
                  <span class="receipt-badge" :class="`receipt-${paragraph.receipt_status}`">
                    {{ paragraph.receipt_status === 'registered' ? '条款回执已登记' : '未登记' }}
                  </span>
                  <span v-if="paragraph.confirmed_at" class="confirmed-tag">已进入确认</span>
                </div>
                <p class="paragraph-text">{{ paragraph.text }}</p>
                <div class="clause-line">
                  <RouterLink v-if="paragraph.clause_id" to="/clause" class="link clause-link">
                    条款 #{{ paragraph.clause_id }} · {{ paragraph.clause_no }}
                  </RouterLink>
                  <span v-else class="muted">待登记条款身份：{{ paragraph.clause_no }}</span>
                </div>
              </div>
            </section>
          </div>

          <div v-if="contractRow.duplicate_pages.length" class="duplicate-box" data-testid="duplicate-result">
            <h5>重复页去重结果</h5>
            <ul>
              <li v-for="duplicate in contractRow.duplicate_pages" :key="duplicate.id">
                第 {{ duplicate.page_no }} 页 {{ duplicate.page_key }} / {{ duplicate.version }}
                第 {{ duplicate.occurrence_no }} 次送达，与来源页 #{{ duplicate.duplicate_of_page_id }} 相同；
                本次重复提交只记录去重结果，不再次登记段落。
              </li>
            </ul>
          </div>
        </article>
      </main>

      <aside v-else class="batch-detail empty-detail">
        <p>选择左侧批次查看合同、页面版本和段落回执。</p>
      </aside>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="batch-create-modal">
      <form class="modal wide-modal" @submit.prevent="submitDraft">
        <h3>新建批量送审</h3>
        <p class="modal-tip">
          提交 JSON 材料即可创建批次。可直接载入标准验收材料：甲完整两页、乙缺第二页、丙含重复页。
        </p>
        <div class="modal-toolbar">
          <button class="btn small" type="button" @click="loadDraft('initial')">载入第一批验收材料</button>
          <button class="btn small" type="button" @click="loadDraft('recovery')">载入同材料恢复批（不自动登记）</button>
        </div>
        <label class="create-field">
          <span>批次材料 JSON</span>
          <textarea v-model="draftText" class="json-editor" rows="18" data-testid="batch-draft-json"></textarea>
        </label>
        <p v-if="draftError" class="error-text">{{ draftError }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" type="submit" data-testid="submit-batch-draft" :disabled="submitting">
            {{ submitting ? '受理中…' : '提交批次送审' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showSupplement" class="modal-backdrop" data-testid="supplement-modal">
      <form class="modal wide-modal" @submit.prevent="submitSupplement">
        <h3>补交页面：{{ supplementTarget?.contract_name }}</h3>
        <p class="modal-tip">补件只更新该合同的缺页资格，不改变其他合同和已登记条款身份。</p>
        <label class="create-field">
          <span>续页 JSON（pages）</span>
          <textarea v-model="supplementText" class="json-editor" rows="14"></textarea>
        </label>
        <p v-if="supplementError" class="error-text">{{ supplementError }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showSupplement = false">取消</button>
          <button class="btn primary" type="submit" :disabled="submitting">受理续页</button>
        </div>
      </form>
    </div>

    <div v-if="showCorrection" class="modal-backdrop" data-testid="correction-modal">
      <form class="modal wide-modal" @submit.prevent="submitCorrection">
        <h3>更正页面版本：{{ correctionTarget?.contract_name }}</h3>
        <p class="modal-tip">更正页使用新版本身份；更正前条款原文保留，早期重放仍指向原件回执。</p>
        <label class="create-field">
          <span>更正页 JSON（包含 version 与 previous_version）</span>
          <textarea v-model="correctionText" class="json-editor" rows="14"></textarea>
        </label>
        <p v-if="correctionError" class="error-text">{{ correctionError }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCorrection = false">取消</button>
          <button class="btn primary" type="submit" :disabled="submitting">登记更正版</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  correctBatchPage,
  getBatchReview,
  getDemoScenario,
  listBatchReviews,
  processBatchReview,
  recoverBatchReview,
  replayBatchReview,
  submitBatchReview,
  supplementBatchContract,
  type BatchContract,
  type BatchSnapshot,
  type BatchSubmitPayload,
  type DemoScenario,
  type PageInput,
} from '@/api/batch-review'

const batches = ref<BatchSnapshot[]>([])
const selectedKey = ref('')
const selectionMap = ref<Record<string, Record<string, boolean>>>({})
const loading = ref(false)
const submitting = ref(false)
const busyKey = ref('')
const successMessage = ref('')
const errorMessage = ref('')

const showCreate = ref(false)
const draftText = ref('{}')
const draftError = ref('')
const demo = ref<DemoScenario | null>(null)
const confirmAfterRegister = ref(false)

const showSupplement = ref(false)
const supplementTarget = ref<BatchContract | null>(null)
const supplementText = ref('{}')
const supplementError = ref('')

const showCorrection = ref(false)
const correctionTarget = ref<BatchContract | null>(null)
const correctionText = ref('{}')
const correctionError = ref('')

const batch = computed<BatchSnapshot | null>(
  () => batches.value.find((item) => item.batch_key === selectedKey.value) ?? null,
)

const selection = computed<Record<string, boolean>>({
  get: () => selectionMap.value[selectedKey.value] ?? {},
  set: (value) => {
    if (selectedKey.value) selectionMap.value[selectedKey.value] = value
  },
})

const selectedContractKeys = computed(() =>
  Object.entries(selection.value)
    .filter(([, checked]) => checked)
    .map(([key]) => key),
)

const allEvaluableSelected = computed(() => {
  const current = batch.value
  if (!current) return false
  const evaluable = current.contracts.filter((item) => item.evaluable)
  return evaluable.length > 0 && evaluable.every((item) => selection.value[item.contract_key])
})

const globalStats = computed(() => ({
  ready: batches.value.reduce((sum, item) => sum + item.ready_contract_count, 0),
  waiting: batches.value.reduce((sum, item) => sum + item.waiting_contract_count, 0),
  duplicates: batches.value.reduce((sum, item) => sum + item.duplicate_page_count, 0),
  receipts: batches.value.reduce((sum, item) => sum + item.receipt_count, 0),
  paragraphs: batches.value.reduce((sum, item) => sum + item.paragraph_total, 0),
}))

function formatTime(value: string | null | undefined): string {
  if (!value) return '—'
  return value.replace('T', ' ').slice(0, 19)
}

function ensureSelection(snapshot: BatchSnapshot) {
  if (!selectionMap.value[snapshot.batch_key]) {
    const map: Record<string, boolean> = {}
    for (const contractRow of snapshot.contracts) {
      map[contractRow.contract_key] = contractRow.evaluable
    }
    selectionMap.value[snapshot.batch_key] = map
  }
}

function upsertBatch(snapshot: BatchSnapshot) {
  const index = batches.value.findIndex((item) => item.batch_key === snapshot.batch_key)
  if (index >= 0) batches.value[index] = snapshot
  else batches.value.push(snapshot)
  selectedKey.value = snapshot.batch_key
  ensureSelection(snapshot)
}

function showSuccess(message: string) {
  successMessage.value = message
  errorMessage.value = ''
}

function showError(error: unknown) {
  errorMessage.value = error instanceof Error ? error.message : '操作失败'
  successMessage.value = ''
}

async function loadBatches(preselectKey?: string) {
  loading.value = true
  errorMessage.value = ''
  try {
    const response = await listBatchReviews()
    batches.value = response.items ?? []
    if (preselectKey) selectedKey.value = preselectKey
    if (!selectedKey.value && batches.value.length) selectedKey.value = batches.value[0].batch_key
    for (const item of batches.value) ensureSelection(item)
    if (selectedKey.value) await selectBatch(selectedKey.value)
  } catch (error) {
    showError(error)
  } finally {
    loading.value = false
  }
}

async function selectBatch(key: string) {
  selectedKey.value = key
  errorMessage.value = ''
  successMessage.value = ''
  try {
    const response = await getBatchReview(key)
    if (response.batch) upsertBatch(response.batch)
  } catch (error) {
    showError(error)
  }
}

async function ensureDemo(): Promise<DemoScenario | null> {
  if (demo.value) return demo.value
  try {
    demo.value = await getDemoScenario()
  } catch (error) {
    showError(error)
  }
  return demo.value
}

async function openCreate() {
  draftError.value = ''
  const scenario = await ensureDemo()
  draftText.value = JSON.stringify(scenario?.initial ?? { contracts: [] }, null, 2)
  showCreate.value = true
}

function loadDraft(kind: 'initial' | 'recovery') {
  if (!demo.value) return
  draftText.value = JSON.stringify(demo.value[kind], null, 2)
  draftError.value = ''
}

async function submitDraft() {
  draftError.value = ''
  let payload: BatchSubmitPayload
  try {
    payload = JSON.parse(draftText.value) as BatchSubmitPayload
    if (!payload.contracts?.length) throw new Error('批次至少需要一个合同')
  } catch (error) {
    draftError.value = error instanceof Error ? `JSON 或材料格式无效：${error.message}` : 'JSON 格式无效'
    return
  }
  submitting.value = true
  try {
    const response = await submitBatchReview(payload)
    if (response.batch) upsertBatch(response.batch)
    showSuccess(response.message ?? '批次送审已受理')
    showCreate.value = false
    await loadBatches(response.batch?.batch_key)
  } catch (error) {
    draftError.value = error instanceof Error ? error.message : '批次提交失败'
  } finally {
    submitting.value = false
  }
}

async function runBatchAction(key: string, busy: string, action: () => Promise<{ message?: string; batch?: BatchSnapshot }>) {
  busyKey.value = busy
  errorMessage.value = ''
  successMessage.value = ''
  try {
    const response = await action()
    if (response.batch) upsertBatch(response.batch)
    showSuccess(response.message ?? '操作已完成')
  } catch (error) {
    showError(error)
  } finally {
    busyKey.value = ''
  }
}

function recoverBatch() {
  if (!batch.value) return
  const key = batch.value.batch_key
  void runBatchAction(`recover-${key}`, 'recover', async () => {
    const response = await recoverBatchReview(key)
    const count = response.batch?.recovered_tasks?.length ?? 0
    return {
      message: response.message ?? `已恢复 ${count} 条中断前条款回执`,
      batch: response.batch,
    }
  })
}

function replayBatch() {
  if (!batch.value) return
  const key = batch.value.batch_key
  void runBatchAction(`replay-${key}`, 'replay', () => replayBatchReview(key))
}

function toggleSelectAll(event: Event) {
  const checked = (event.target as HTMLInputElement).checked
  const map = selectionMap.value[selectedKey.value]
  if (!map || !batch.value) return
  for (const contractRow of batch.value.contracts) {
    if (contractRow.evaluable) map[contractRow.contract_key] = checked
  }
}

function processSelected(mode: 'next' | 'all') {
  if (!batch.value) return
  const keys = selectedContractKeys.value
  if (!keys.length) {
    showError(new Error('请至少勾选一个可评估合同'))
    return
  }
  const key = batch.value.batch_key
  void runBatchAction(`process-${mode}`, mode === 'next' ? 'process-next' : 'process-all', async () => {
    const response = await processBatchReview(key, {
      contract_keys: keys,
      mode,
      confirm: confirmAfterRegister.value,
    })
    const skipped = response.skipped ?? []
    const message = skipped.length
      ? `已推进 ${response.steps?.length ?? 0} 个段落；${skipped.map((item) => `${item.contract_key}：${item.reason}`).join('；')}`
      : response.message ?? '所选合同已逐条推进'
    return { message, batch: response.batch }
  })
}

function processOneContract(contractRow: BatchContract, mode: 'next' | 'all') {
  if (!batch.value) return
  const key = batch.value.batch_key
  void runBatchAction(`process-${contractRow.contract_key}-${mode}`, `process-${contractRow.contract_key}`, async () => {
    const response = await processBatchReview(key, {
      contract_keys: [contractRow.contract_key],
      mode,
      confirm: confirmAfterRegister.value,
    })
    return { message: response.message ?? `${contractRow.contract_name}已推进`, batch: response.batch }
  })
}

function defaultSupplementText(contractRow: BatchContract): string {
  const missingPage = contractRow.missing_pages[0] ?? contractRow.expected_pages[0] ?? 1
  const pageKey = `P${missingPage}`
  const template: PageInput = {
    page_no: missingPage,
    page_key: pageKey,
    version: 'v1',
    paragraphs: [
      {
        paragraph_key: `${pageKey}-P1`,
        text: '请在此粘贴续页段落原文。',
        classification: '待分类',
      },
    ],
  }
  return JSON.stringify({ pages: [template] }, null, 2)
}

async function openSupplement(contractRow: BatchContract) {
  supplementTarget.value = contractRow
  supplementError.value = ''
  const scenario = await ensureDemo()
  if (contractRow.contract_key === 'B' && scenario) {
    supplementText.value = JSON.stringify(scenario.b_supplement, null, 2)
  } else {
    supplementText.value = defaultSupplementText(contractRow)
  }
  showSupplement.value = true
}

async function submitSupplement() {
  if (!batch.value || !supplementTarget.value) return
  supplementError.value = ''
  let pages: PageInput[]
  try {
    const parsed = JSON.parse(supplementText.value) as { pages?: PageInput[] } | PageInput[]
    pages = Array.isArray(parsed) ? parsed : parsed.pages ?? []
    if (!pages.length) throw new Error('续页至少包含一页和一个段落')
  } catch (error) {
    supplementError.value = error instanceof Error ? error.message : '续页 JSON 无效'
    return
  }
  submitting.value = true
  try {
    const response = await supplementBatchContract(
      batch.value.batch_key,
      supplementTarget.value.contract_key,
      { pages, auto_process: false },
    )
    if (response.batch) upsertBatch(response.batch)
    showSuccess(response.message ?? '续页已受理，仅更新该合同资格')
    showSupplement.value = false
  } catch (error) {
    supplementError.value = error instanceof Error ? error.message : '续页提交失败'
  } finally {
    submitting.value = false
  }
}

function defaultCorrectionText(contractRow: BatchContract): string {
  const latest = contractRow.accepted_pages.slice(-1)[0]
  const page: PageInput = {
    page_no: latest?.page_no ?? 1,
    page_key: latest?.page_key ?? 'P1',
    version: 'v2',
    previous_version: latest?.version ?? 'v1',
    paragraphs: (latest?.paragraphs ?? []).map((paragraph) => ({
      paragraph_key: paragraph.paragraph_key,
      text: paragraph.text,
      classification: paragraph.classification,
    })),
  }
  return JSON.stringify(page, null, 2)
}

async function openCorrection(contractRow: BatchContract) {
  correctionTarget.value = contractRow
  correctionError.value = ''
  const scenario = await ensureDemo()
  if (contractRow.contract_key === 'A' && scenario) {
    correctionText.value = JSON.stringify(scenario.a_correction, null, 2)
  } else {
    correctionText.value = defaultCorrectionText(contractRow)
  }
  showCorrection.value = true
}

async function submitCorrection() {
  if (!batch.value || !correctionTarget.value) return
  correctionError.value = ''
  let page: PageInput
  try {
    page = JSON.parse(correctionText.value) as PageInput
    if (!page.paragraphs?.length) throw new Error('更正页至少包含一个段落')
  } catch (error) {
    correctionError.value = error instanceof Error ? error.message : '更正页 JSON 无效'
    return
  }
  submitting.value = true
  try {
    const response = await correctBatchPage(batch.value.batch_key, correctionTarget.value.contract_key, page, {
      auto_process: true,
    })
    if (response.batch) upsertBatch(response.batch)
    showSuccess(response.message ?? '更正版已登记，原件记录保留')
    showCorrection.value = false
  } catch (error) {
    correctionError.value = error instanceof Error ? error.message : '更正提交失败'
  } finally {
    submitting.value = false
  }
}

onMounted(() => {
  void loadBatches()
  void ensureDemo()
})
</script>

<style scoped>
.batch-layout {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.batch-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  position: sticky;
  top: 16px;
}
.batch-item {
  width: 100%;
  text-align: left;
  border: 1px solid var(--border);
  background: #fff;
  border-radius: 10px;
  padding: 12px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.batch-item.active {
  border-color: var(--brand);
  box-shadow: 0 0 0 2px rgb(31 111 235 / 16%);
}
.batch-item strong { font-size: 14px; word-break: break-all; }
.batch-overall { font-size: 13px; color: #175849; font-weight: 700; }
.batch-item small { color: var(--muted); line-height: 1.5; }
.batch-detail {
  background: transparent;
  min-width: 0;
}
.empty-detail {
  border: 1px dashed var(--border);
  border-radius: 12px;
  background: #fff;
  padding: 40px;
  color: var(--muted);
  text-align: center;
}
.detail-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
  margin-bottom: 12px;
}
.detail-head h3 { margin: 0 0 6px; font-size: 20px; }
.detail-sub { margin: 0; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; color: var(--muted); font-size: 12px; }
.detail-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.selection-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  background: #e6ede7;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 14px;
  font-size: 13px;
}
.select-all, .contract-check, .confirm-check { display: inline-flex; align-items: center; gap: 6px; font-weight: 700; }
.confirm-check { font-weight: 500; color: #334155; }
.contract-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
  margin-bottom: 16px;
}
.contract-card[data-readiness='waiting_pages'] { border-left: 5px solid #d97706; }
.contract-card[data-readiness='ready'] { border-left: 5px solid #16a34a; }
.contract-card[data-readiness='registering'] { border-left: 5px solid #2563eb; }
.contract-head { display: flex; align-items: center; gap: 12px; }
.contract-check input { width: 18px; height: 18px; }
.contract-title { flex: 1; min-width: 0; }
.contract-title h4 { margin: 0; font-size: 17px; }
.contract-title span { color: var(--muted); font-size: 12px; }
.badge {
  display: inline-flex;
  align-items: center;
  border-radius: 999px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
  background: #e5e7eb;
  color: #374151;
}
.badge-ready { background: #dcfce7; color: #166534; }
.badge-waiting_pages { background: #fef3c7; color: #92400e; }
.badge-registering { background: #dbeafe; color: #1e40af; }
.badge-neutral { background: #eef2f7; color: #475569; }
.contract-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin: 12px 0;
  font-size: 13px;
  color: #334155;
}
.warn-text, .warn-value { color: #b45309; }
.duplicate-text { color: #9a3412; }
.contract-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.btn.small { min-height: 32px; padding: 4px 10px; font-size: 12px; }
.version-row { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.version-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  border: 1px solid var(--border);
  background: #f8fafc;
  border-radius: 8px;
  padding: 6px 9px;
  font-size: 12px;
}
.version-name { font-weight: 800; color: #175849; }
.clause-no-chip {
  font-family: 'IBM Plex Mono', monospace;
  background: #e6ede7;
  border-radius: 4px;
  padding: 2px 5px;
  color: #344e40;
}
.pages-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
.page-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px; background: #fbfdfb; min-width: 0; }
.page-card h5 { margin: 0 0 8px; font-size: 14px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.page-kind { font-size: 11px; color: #50665e; background: #e6ede7; border-radius: 4px; padding: 2px 6px; }
.page-content { color: var(--muted); font-size: 12px; margin: 0 0 10px; }
.paragraph-row { border-top: 1px dashed var(--border); padding: 10px 0; }
.paragraph-head { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-bottom: 6px; }
.paragraph-key { font-family: 'IBM Plex Mono', monospace; font-size: 12px; font-weight: 700; color: #173c32; }
.class-tag { font-size: 11px; background: #eef2ff; color: #3730a3; border-radius: 4px; padding: 2px 6px; }
.receipt-badge { font-size: 11px; border-radius: 999px; padding: 2px 8px; }
.receipt-registered { background: #dcfce7; color: #166534; }
.receipt-pending { background: #fee2e2; color: #991b1b; }
.confirmed-tag { font-size: 11px; color: #1d4ed8; }
.paragraph-text { margin: 0 0 6px; font-size: 13px; line-height: 1.65; }
.clause-line { font-size: 12px; word-break: break-all; }
.clause-link { font-family: 'IBM Plex Mono', monospace; }
.duplicate-box { margin-top: 12px; border: 1px solid #fed7aa; background: #fff7ed; border-radius: 10px; padding: 10px 12px; }
.duplicate-box h5 { margin: 0 0 6px; color: #9a3412; }
.duplicate-box ul { margin: 0; padding-left: 18px; font-size: 12px; line-height: 1.7; color: #7c2d12; }
.alert { border-radius: 8px; padding: 10px 12px; font-size: 13px; margin: 0 0 12px; }
.alert.error { background: #fef2f2; border: 1px solid #fecaca; color: #b42318; }
.alert.success { background: #ecfdf5; border: 1px solid #bbf7d0; color: #166534; }
.wide-modal { width: min(860px, 100%); }
.modal-tip { color: var(--muted); font-size: 13px; line-height: 1.6; margin: 0 0 12px; }
.modal-toolbar { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.json-editor {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid #9eafa4;
  border-radius: 8px;
  padding: 10px;
  font-family: 'IBM Plex Mono', ui-monospace, monospace;
  font-size: 12px;
  line-height: 1.5;
  resize: vertical;
}
.muted { color: var(--muted); }
@media (max-width: 1080px) {
  .batch-layout { grid-template-columns: 1fr; }
  .batch-list { position: static; display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); }
}
</style>
