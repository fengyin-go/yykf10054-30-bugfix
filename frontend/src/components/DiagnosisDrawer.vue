<template>
  <Teleport to="body">
    <div class="diag-backdrop" data-testid="diagnosis-drawer-backdrop" @click.self="emit('close')">
      <aside class="diag-drawer" role="dialog" aria-modal="true" aria-label="症状判定与证据复核">
        <header class="dd-head">
          <div class="dd-title-wrap">
            <h3>{{ isReview ? '人工研判 · 可复核症状判定与签字' : '诊断预测 · 症状判定与分类依据' }}</h3>
            <p class="dd-sub">
              <span class="dd-code">{{ caseData?.code || code || '未关联事件' }}</span>
              <span v-if="caseData?.device_name"> · {{ caseData.device_name }}</span>
              <button class="link dd-refresh" type="button" data-testid="drawer-refresh" @click="load()">刷新证据</button>
            </p>
          </div>
          <button class="btn ghost dd-close" type="button" data-testid="drawer-close" @click="emit('close')">关闭 ✕</button>
        </header>

        <div class="dd-body">
          <div v-if="loading" class="dd-state">证据链加载中…</div>
          <div v-else-if="error" class="dd-state dd-error-box">
            {{ error }}
            <button class="btn" type="button" @click="load()">重试</button>
          </div>

          <template v-else-if="caseData">
            <!-- 最新分类横幅 -->
            <section class="dd-banner" :data-category="caseData.current.category" data-testid="classification-banner">
              <div class="dd-banner-row">
                <span class="dd-cat">{{ caseData.current.category }}</span>
                <span class="dd-conf">置信度 {{ (caseData.current.confidence * 100).toFixed(0) }}%</span>
                <span class="dd-basis">{{ basisLabel(caseData.current.basis) }}</span>
              </div>
              <p class="dd-reason" data-testid="classification-reason">{{ caseData.current.reason }}</p>
              <div class="dd-hash-line">
                <span>当前证据指纹：<code>{{ caseData.current.evidence_hash }}</code></span>
                <button class="link" type="button" @click="copyHash(caseData.current.evidence_hash)">复制指纹</button>
                <span v-if="copyNotice" class="dd-copy-notice">{{ copyNotice }}</span>
              </div>
            </section>

            <!-- 来源 + 逐句症状判定 -->
            <section class="dd-section">
              <h4>文本来源与逐句症状判定
                <span class="dd-section-count">{{ caseData.sources.length }} 个来源 · {{ caseData.current.findings.length }} 项模型症状</span>
              </h4>
              <p class="dd-section-hint">每一项模型症状都标注极性、否定词、归属分类与实际所在原句，可回到来源文本逐句核对；被否认的症状只留痕，不进入故障贡献。</p>
              <div v-for="src in caseData.sources" :key="src.source_id" class="dd-source" :data-source-id="src.source_id">
                <div class="dd-source-head">
                  <span class="dd-source-name">{{ src.name }}</span>
                  <span class="dd-source-id">{{ src.source_id }}</span>
                  <span class="dd-source-time">{{ formatTime(src.received_at) }}</span>
                </div>
                <blockquote class="dd-source-text">{{ src.text }}</blockquote>
                <ul class="dd-findings">
                  <li
                    v-for="f in findingsOf(src.source_id)"
                    :key="f.finding_id"
                    class="dd-finding"
                    :class="f.polarity"
                    :data-testid="`finding-${f.finding_id}`"
                  >
                    <div class="dd-finding-line">
                      <span class="dd-symptom">{{ f.symptom }}</span>
                      <span class="dd-cat-tag">{{ f.category }}</span>
                      <span class="dd-polarity" :class="f.polarity">
                        <template v-if="f.polarity === 'confirmed'">✓ 确认 · 计入故障贡献</template>
                        <template v-else>✕ 否认（{{ f.negation_cue || '否定' }}）· 排除贡献</template>
                      </span>
                      <span class="dd-fid" :title="f.finding_id">{{ f.finding_id }}</span>
                    </div>
                    <div class="dd-sentence">
                      <span class="dd-sentence-tag">第 {{ f.sentence_index }} 句原文回查：</span>{{ f.sentence }}
                    </div>
                  </li>
                </ul>
              </div>
            </section>

            <!-- 快照与时间线 -->
            <section class="dd-section">
              <h4>证据快照与流转记录</h4>
              <div class="dd-snapshots">
                <div
                  v-for="s in [...caseData.snapshots].reverse()"
                  :key="s.snapshot_id"
                  class="dd-snap"
                  :class="{ selected: s.snapshot_id === selectedSnapshotId }"
                >
                  <span class="dd-snap-ver">v{{ s.version }}</span>
                  <span class="dd-snap-cat">{{ s.category }} · {{ s.confidence.toFixed(2) }}</span>
                  <span class="dd-snap-src" :title="s.source_ids.join('、')">来源：{{ s.source_ids.join('、') }}</span>
                  <span class="dd-hash" :title="s.evidence_hash">{{ shortHash(s.evidence_hash) }}</span>
                </div>
              </div>
              <ol class="dd-timeline" data-testid="evidence-timeline">
                <li v-for="(event, index) in caseData.timeline" :key="index" class="dd-tl-item">
                  <span class="dd-tl-at">{{ formatTime(event.at) }}</span>
                  <span class="dd-tl-type" :data-type="event.type">{{ timelineLabel(event.type) }}</span>
                  <span class="dd-tl-detail">{{ event.detail }}</span>
                </li>
              </ol>
            </section>

            <!-- 追加来源 -->
            <section class="dd-section">
              <h4>追加文本来源（后到证据的唯一入口）</h4>
              <p class="dd-section-hint">来源只追加、不可修改或删除；新来源会生成新快照与新分类，但不会改动任何已签出的回执。</p>
              <div v-if="!showAdd">
                <button class="btn" type="button" data-testid="open-add-source" @click="showAdd = true">录入补报来源</button>
              </div>
              <form v-else class="dd-add-form" @submit.prevent="submitSource">
                <input
                  v-model="addName"
                  class="dd-input"
                  data-testid="add-source-name"
                  placeholder="来源名称，例如：签字途中补报·振动复测"
                />
                <textarea
                  v-model="addText"
                  class="dd-input"
                  rows="3"
                  data-testid="add-source-text"
                  placeholder="粘贴该来源的诊断文本；系统会逐句抽取症状并标注确认/否认"
                ></textarea>
                <div class="dd-actions">
                  <button class="btn ghost" type="button" @click="fillLateDemo">填入矛盾补报示例文本</button>
                  <button class="btn" type="button" @click="showAdd = false">取消</button>
                  <button class="btn primary" type="submit" data-testid="submit-add-source" :disabled="adding">
                    {{ adding ? '提交中…' : '追加来源并重新判定' }}
                  </button>
                </div>
                <p v-if="addError" class="error-text" data-testid="add-source-error">{{ addError }}</p>
              </form>
            </section>

            <!-- 人工研判签字区 -->
            <section v-if="isReview" class="dd-section dd-sign-section">
              <h4>人工研判检查与签字回执</h4>
              <div class="dd-round-tabs" data-testid="round-tabs">
                <button
                  v-for="round in caseData.review_rounds"
                  :key="round.review_id"
                  type="button"
                  class="dd-round-tab"
                  :class="{ active: round.review_id === activeReviewId, signed: round.status === '已确认' }"
                  :data-testid="`round-tab-${round.round}`"
                  @click="selectRound(round.review_id)"
                >
                  第 {{ round.round }} 轮 · {{ round.review_no }} · {{ round.status }}
                </button>
              </div>

              <!-- 已冻结回执 -->
              <div v-if="activeRound?.receipt" class="dd-receipt" data-testid="receipt-card">
                <div class="dd-receipt-head">
                  <span class="dd-receipt-no">签字回执 {{ activeRound.receipt.receipt_no }}</span>
                  <span class="dd-receipt-seal">证据绑定 · 已冻结</span>
                </div>
                <dl class="dd-receipt-dl">
                  <dt>签字结论</dt>
                  <dd>
                    <span class="dd-receipt-cat" :data-category="activeRound.receipt.conclusion_category">
                      {{ activeRound.receipt.conclusion_category }}
                    </span>
                    <span class="dd-receipt-conclusion-text">{{ activeRound.receipt.conclusion }}</span>
                  </dd>
                  <dt>签字人 / 时间</dt>
                  <dd>{{ activeRound.receipt.signer }} · {{ formatTime(activeRound.receipt.signed_at) }}</dd>
                  <dt>研判意见</dt>
                  <dd>{{ activeRound.receipt.opinion }}</dd>
                  <dt>采用快照</dt>
                  <dd>{{ activeRound.receipt.snapshot_id }}（v{{ snapshotVersion(activeRound.receipt.snapshot_id) }}）</dd>
                  <dt>证据指纹</dt>
                  <dd class="dd-mono">{{ activeRound.receipt.evidence_hash }}</dd>
                  <dt>采用来源</dt>
                  <dd>{{ activeRound.receipt.adopted_source_ids.join('、') }}；
                    回执内固化 {{ activeRound.receipt.adopted_findings.length }} 项症状判定与原句</dd>
                  <dt>核对记录</dt>
                  <dd>签字前已逐项核对 {{ activeRound.receipt.checked_findings.length }} 项症状判定</dd>
                </dl>
                <p class="dd-receipt-note">
                  本回执与签字当次采用的实际证据一一对应；之后到达的矛盾证据只记录在上方时间线和后续复查轮次中，
                  <strong>不会改写本回执的来源、指纹与结论</strong>，原结论与随后证据均可在此详情中追溯。
                </p>
              </div>

              <!-- 待签字表单 -->
              <form
                v-else-if="activeRound && activeRound.status === '待确认'"
                class="dd-sign-form"
                data-testid="sign-form"
                @submit.prevent="submitSign"
              >
                <p class="dd-sign-hint">
                  请对照上方逐句判定清单逐项核对（每项都可回查原句与来源）；全部勾选后才能签字。
                  签字回执将绑定所选证据快照及其指纹。
                </p>
                <label class="dd-field">
                  <span>当次采用的证据快照</span>
                  <select v-model="selectedSnapshotId" class="dd-input" data-testid="sign-snapshot" @change="onSnapshotChange">
                    <option v-for="s in [...caseData.snapshots].reverse()" :key="s.snapshot_id" :value="s.snapshot_id">
                      v{{ s.version }} · {{ s.category }}（{{ s.confidence.toFixed(2) }}）·
                      {{ s.source_ids.join('、') }} · {{ shortHash(s.evidence_hash) }}
                    </option>
                  </select>
                </label>
                <div class="dd-checklist" data-testid="checklist">
                  <div class="dd-checklist-head">
                    <label class="dd-check-all">
                      <input type="checkbox" :checked="allChecked" data-testid="check-all" @change="toggleAll" />
                      <span>全部核对（已勾 {{ checkedSnapshotCount }}/{{ selectedSnapshot?.findings.length ?? 0 }}）</span>
                    </label>
                  </div>
                  <label
                    v-for="f in selectedSnapshot?.findings ?? []"
                    :key="f.finding_id"
                    class="dd-check-item"
                    :class="f.polarity"
                  >
                    <input
                      v-model="checked"
                      type="checkbox"
                      :value="f.finding_id"
                      :data-testid="`check-${f.finding_id}`"
                    />
                    <span class="dd-check-text">
                      <strong>{{ f.symptom }}</strong>（{{ f.category }}）判定为
                      <span :class="f.polarity">{{ f.polarity === 'confirmed' ? '确认' : `否认（${f.negation_cue || '否定'}）` }}</span>
                      ｜来源「{{ f.source_name }}」第 {{ f.sentence_index }} 句：{{ f.sentence }}
                    </span>
                  </label>
                </div>
                <label class="dd-field">
                  <span>签字人</span>
                  <input v-model="signer" class="dd-input" data-testid="signer" placeholder="研判工程师姓名" />
                </label>
                <label class="dd-field">
                  <span>研判意见（核对结论）</span>
                  <textarea v-model="opinion" class="dd-input" rows="3" data-testid="sign-opinion"
                    placeholder="说明逐项核对结果与采纳结论"></textarea>
                </label>
                <div class="dd-actions">
                  <button type="submit" class="btn primary" data-testid="sign-review" :disabled="signing || !canSign">
                    {{ signing ? '签字回执生成中…' : '核对无误，签字并生成回执' }}
                  </button>
                  <span v-if="!canSign" class="error-text dd-inline-error">
                    请勾选核对全部症状判定，并填写签字人与意见
                  </span>
                </div>
                <p v-if="signError" class="error-text" data-testid="sign-error">{{ signError }}</p>
                <p v-if="notice" class="dd-notice">{{ notice }}</p>
              </form>

              <!-- 合法复查 -->
              <div class="dd-recheck" data-testid="recheck-box">
                <h5>后到矛盾证据 · 从合法依据办理复查</h5>
                <p class="dd-muted">
                  存在已签回执、且其后追加了未被该回执采用的新来源时，可凭新证据发起新一轮复查；
                  系统会生成新的研判单与新回执，原签字来源保持不变。
                </p>
                <textarea
                  v-model="recheckReason"
                  class="dd-input"
                  rows="2"
                  data-testid="recheck-reason"
                  placeholder="写明复查依据，例如：第二来源复测确认振动异常，与原否认结论矛盾"
                ></textarea>
                <div class="dd-actions">
                  <button type="button" class="btn primary" data-testid="start-recheck" :disabled="rechecking" @click="submitRecheck">
                    {{ rechecking ? '复查单建立中…' : '以新证据发起复查' }}
                  </button>
                  <span v-if="recheckError" class="error-text">{{ recheckError }}</span>
                </div>
              </div>
            </section>

            <!-- 预测模式：关联研判概览 -->
            <section v-else class="dd-section">
              <h4>关联人工研判与回执</h4>
              <div v-if="!caseData.review_rounds.length" class="dd-muted">该预测事件暂无人研判轮次。</div>
              <ul v-else class="dd-round-list">
                <li v-for="round in caseData.review_rounds" :key="round.review_id">
                  <span class="dd-round-no">{{ round.review_no }}</span>
                  <span class="dd-round-status" :class="round.status">{{ round.status }}</span>
                  <span v-if="round.receipt" class="dd-round-receipt">
                    回执 {{ round.receipt.receipt_no }} ｜ 结论
                    <strong :data-category="round.receipt.conclusion_category">{{ round.receipt.conclusion_category }}</strong>
                    ｜ {{ formatTime(round.receipt.signed_at) }}
                  </span>
                </li>
              </ul>
              <RouterLink class="btn primary dd-goto-review" to="/review">前往人工研判页面核对签字</RouterLink>
              <p v-if="notice" class="dd-notice">{{ notice }}</p>
            </section>
          </template>
        </div>
      </aside>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { addCaseSource, getCase, requestRecheck, signReview } from '@/api/diagnosis'
import type { EntryRow } from '@/data/types'
import type {
  DiagnosisCase,
  EvidenceSnapshot,
  LinkedRow,
  SymptomFinding,
} from '@/data/diagnosis'

const props = defineProps<{ moduleKey: string; row: EntryRow }>()
const emit = defineEmits<{ close: []; changed: [] }>()

const linked = props.row as unknown as LinkedRow
const code = String(linked.event_id ?? '')
const isReview = computed(() => props.moduleKey === 'review')

const LATE_DEMO_TEXT =
  '振动复测补报（第二来源）：现场复测确认振动异常，驱动端轴承振动幅值超标，复测发现异响，建议按轴承故障安排处置。'

const caseData = ref<DiagnosisCase | null>(null)
const loading = ref(true)
const error = ref('')
const notice = ref('')
const copyNotice = ref('')

const activeReviewId = ref<number>(Number(props.row.id))
const selectedSnapshotId = ref('')
const checked = ref<string[]>([])
const signer = ref(String(linked.负责人 ?? '李研判'))
const opinion = ref('')
const signing = ref(false)
const signError = ref('')

const recheckReason = ref('第二来源复测出现与原签字结论矛盾的振动异常证据，申请复查。')
const rechecking = ref(false)
const recheckError = ref('')

const showAdd = ref(false)
const addName = ref('')
const addText = ref('')
const adding = ref(false)
const addError = ref('')

const selectedSnapshot = computed<EvidenceSnapshot | null>(() => {
  const snapshots = caseData.value?.snapshots ?? []
  return snapshots.find((s) => s.snapshot_id === selectedSnapshotId.value) ?? snapshots[snapshots.length - 1] ?? null
})

const snapshotIdSet = computed<Set<string>>(
  () => new Set(selectedSnapshot.value?.findings.map((f) => f.finding_id) ?? []),
)
const checkedSnapshotCount = computed(
  () => (selectedSnapshot.value?.findings ?? []).filter((f) => checked.value.includes(f.finding_id)).length,
)
const allChecked = computed(
  () => snapshotIdSet.value.size > 0 && [...snapshotIdSet.value].every((id) => checked.value.includes(id)),
)
const activeRound = computed(() =>
  caseData.value?.review_rounds.find((r) => r.review_id === activeReviewId.value) ?? null,
)
const canSign = computed(
  () =>
    !!activeRound.value &&
    activeRound.value.status === '待确认' &&
    allChecked.value &&
    signer.value.trim().length > 0 &&
    opinion.value.trim().length > 0,
)

function findingsOf(sourceId: string): SymptomFinding[] {
  return caseData.value?.current.findings.filter((f) => f.source_id === sourceId) ?? []
}

function formatTime(value?: string | null): string {
  if (!value) return '—'
  return value.replace('T', ' ').slice(0, 16)
}

function shortHash(hash?: string): string {
  return hash ? `${hash.slice(0, 12)}…` : '—'
}

function snapshotVersion(snapshotId: string): number | string {
  return caseData.value?.snapshots.find((s) => s.snapshot_id === snapshotId)?.version ?? '?'
}

function basisLabel(basis: string): string {
  const map: Record<string, string> = {
    confirmed_symptoms: '有确认症状支撑',
    denied_only: '仅见否认症状 → 未知',
    no_keyword: '未命中症状词 → 未知',
  }
  return map[basis] ?? basis
}

function timelineLabel(type: string): string {
  const map: Record<string, string> = {
    case_created: '建案',
    evidence_received: '证据入库',
    prediction_generated: '预测生成',
    review_opened: '研判开单',
    review_signed: '签字回执',
    recheck_requested: '发起复查',
  }
  return map[type] ?? type
}

async function copyHash(hash: string) {
  try {
    await navigator.clipboard.writeText(hash)
    copyNotice.value = '指纹已复制'
  } catch {
    copyNotice.value = '复制失败，请手动选择'
  }
  window.setTimeout(() => (copyNotice.value = ''), 2000)
}

function applySnapshotChecks(snapshot: EvidenceSnapshot | null) {
  checked.value = snapshot ? snapshot.findings.map((f) => f.finding_id) : []
}

function onSnapshotChange() {
  applySnapshotChecks(selectedSnapshot.value)
}

function toggleAll(event: Event) {
  const target = event.target as HTMLInputElement
  const ids = [...snapshotIdSet.value]
  if (target.checked) {
    checked.value = Array.from(new Set([...checked.value, ...ids]))
  } else {
    checked.value = checked.value.filter((id) => !snapshotIdSet.value.has(id))
  }
}

function selectRound(reviewId: number) {
  activeReviewId.value = reviewId
  const round = caseData.value?.review_rounds.find((r) => r.review_id === reviewId)
  if (round && round.status === '待确认') {
    const snapshots = caseData.value?.snapshots ?? []
    const latest = snapshots[snapshots.length - 1]
    if (latest) {
      selectedSnapshotId.value = latest.snapshot_id
      applySnapshotChecks(latest)
    }
  }
}

async function load() {
  if (!code) {
    error.value = '该记录未关联诊断证据事件（event_id 缺失）'
    loading.value = false
    return
  }
  loading.value = true
  error.value = ''
  try {
    const data = await getCase(code)
    caseData.value = data
    const stillExists = data.snapshots.some((s) => s.snapshot_id === selectedSnapshotId.value)
    if (!stillExists) {
      selectedSnapshotId.value = data.snapshots[data.snapshots.length - 1]?.snapshot_id ?? ''
      applySnapshotChecks(selectedSnapshot.value)
    }
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '证据链加载失败'
  } finally {
    loading.value = false
  }
}

function fillLateDemo() {
  addName.value = '签字途中补报·振动复测'
  addText.value = LATE_DEMO_TEXT
}

async function submitSource() {
  addError.value = ''
  if (!addText.value.trim()) {
    addError.value = '请填写来源文本'
    return
  }
  adding.value = true
  try {
    const result = await addCaseSource(code, {
      name: addName.value.trim() || `补报来源 ${formatTime(new Date().toISOString())}`,
      text: addText.value.trim(),
    })
    notice.value = result.message
    addName.value = ''
    addText.value = ''
    showAdd.value = false
    emit('changed')
    await load()
  } catch (exc) {
    addError.value = exc instanceof Error ? exc.message : '来源追加失败'
  } finally {
    adding.value = false
  }
}

async function submitSign() {
  signError.value = ''
  if (!activeRound.value) return
  signing.value = true
  try {
    const result = await signReview(activeReviewId.value, {
      signer: signer.value.trim(),
      opinion: opinion.value.trim(),
      checked_findings: checked.value,
      snapshot_id: selectedSnapshot.value?.snapshot_id,
    })
    notice.value = result.message
    emit('changed')
    await load()
  } catch (exc) {
    signError.value = exc instanceof Error ? exc.message : '签字失败'
  } finally {
    signing.value = false
  }
}

async function submitRecheck() {
  recheckError.value = ''
  if (!recheckReason.value.trim()) {
    recheckError.value = '请填写复查依据'
    return
  }
  rechecking.value = true
  try {
    const result = await requestRecheck(code, {
      reason: recheckReason.value.trim(),
      requested_by: signer.value.trim() || '值班工程师',
    })
    notice.value = result.message
    emit('changed')
    await load()
    const newId = (result.review as LinkedRow | undefined)?.id
    if (typeof newId === 'number') selectRound(newId)
  } catch (exc) {
    recheckError.value = exc instanceof Error ? exc.message : '复查发起失败'
  } finally {
    rechecking.value = false
  }
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') emit('close')
}

onMounted(() => {
  void load()
  window.addEventListener('keydown', onKeydown)
})
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<style scoped>
.diag-backdrop {
  position: fixed;
  inset: 0;
  z-index: 60;
  background: rgb(15 23 42 / 42%);
  display: flex;
  justify-content: flex-end;
}
.diag-drawer {
  width: min(920px, 97vw);
  height: 100dvh;
  background: #f6f8f7;
  box-shadow: -18px 0 50px rgb(15 23 42 / 25%);
  display: flex;
  flex-direction: column;
  animation: dd-slide 0.18s ease-out;
}
@keyframes dd-slide {
  from { transform: translateX(40px); opacity: 0.4; }
  to { transform: translateX(0); opacity: 1; }
}
.dd-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 20px;
  background: #173c32;
  color: #eaf3ee;
  flex-shrink: 0;
}
.dd-head h3 { margin: 0; font-size: 17px; }
.dd-sub { margin: 6px 0 0; font-size: 12.5px; color: #c4d6cc; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.dd-code { font-family: 'IBM Plex Mono', monospace; }
.dd-refresh { color: #bfe3cf; font-size: 12px; }
.dd-close { min-height: 36px; padding: 4px 12px; background: transparent; color: #eaf3ee; border-color: #4a6b5e; }
.dd-body { padding: 16px 20px 40px; overflow-y: auto; display: flex; flex-direction: column; gap: 16px; }
.dd-state { padding: 40px; text-align: center; color: #50665e; }
.dd-error-box { color: #b42318; display: flex; flex-direction: column; gap: 12px; align-items: center; }

.dd-banner { background: #fff; border: 1px solid #cfdbd5; border-left: 6px solid #64748b; border-radius: 10px; padding: 14px 16px; }
.dd-banner[data-category='电气故障'] { border-left-color: #b7791f; }
.dd-banner[data-category='轴承故障'] { border-left-color: #b42318; }
.dd-banner[data-category='未知'] { border-left-color: #64748b; }
.dd-banner-row { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
.dd-cat { font-size: 26px; font-weight: 800; color: #192e27; }
.dd-conf { font-family: 'IBM Plex Mono', monospace; font-size: 15px; color: #175849; font-weight: 700; }
.dd-basis { font-size: 12px; background: #e6ede7; color: #344e40; border-radius: 999px; padding: 2px 10px; }
.dd-reason { margin: 8px 0; font-size: 13px; line-height: 1.7; color: #33443d; }
.dd-hash-line { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; font-size: 12px; color: #50665e; }
.dd-hash-line code, .dd-mono { font-family: 'IBM Plex Mono', monospace; font-size: 11.5px; word-break: break-all; }
.dd-copy-notice { color: #175849; font-weight: 600; }

.dd-section { background: #fff; border: 1px solid #cfdbd5; border-radius: 10px; padding: 14px 16px; }
.dd-section h4 { margin: 0 0 6px; font-size: 15px; color: #192e27; display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.dd-section-count { font-size: 12px; font-weight: 400; color: #50665e; }
.dd-section-hint { margin: 0 0 12px; font-size: 12.5px; color: #50665e; line-height: 1.6; }

.dd-source { border: 1px solid #e2e8e4; border-radius: 8px; padding: 10px 12px; margin-bottom: 12px; background: #fbfcfb; }
.dd-source-head { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 6px; }
.dd-source-name { font-weight: 700; font-size: 13.5px; color: #173c32; }
.dd-source-id { font-family: monospace; font-size: 11.5px; background: #e6ede7; color: #344e40; border-radius: 4px; padding: 1px 6px; }
.dd-source-time { margin-left: auto; font-size: 11.5px; color: #7a8a83; }
.dd-source-text { margin: 0 0 10px; padding: 8px 12px; border-left: 3px solid #708c70; background: #f2f5f0; border-radius: 0 6px 6px 0; font-size: 13px; line-height: 1.8; color: #26382f; }
.dd-findings { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.dd-finding { border: 1px solid #e2e8e4; border-radius: 8px; padding: 8px 10px; }
.dd-finding.confirmed { border-color: #bfe0cd; background: #f3faf6; }
.dd-finding.denied { border-color: #f0c9c4; background: #fdf5f4; }
.dd-finding-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.dd-symptom { font-weight: 800; font-size: 14px; color: #192e27; }
.dd-cat-tag { font-size: 11.5px; background: #173c32; color: #fff; border-radius: 4px; padding: 1px 8px; }
.dd-polarity { font-size: 12px; font-weight: 700; border-radius: 999px; padding: 2px 10px; }
.dd-polarity.confirmed { background: #d8f0e2; color: #11633c; }
.dd-polarity.denied { background: #fadcd7; color: #9b1c12; }
.dd-fid { margin-left: auto; font-family: monospace; font-size: 10.5px; color: #94a3b8; }
.dd-sentence { margin-top: 5px; font-size: 12.5px; line-height: 1.7; color: #44544d; }
.dd-sentence-tag { color: #7a8a83; }

.dd-snapshots { display: flex; flex-direction: column; gap: 6px; margin-bottom: 12px; }
.dd-snap { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; border: 1px solid #e2e8e4; border-radius: 6px; padding: 6px 10px; font-size: 12.5px; }
.dd-snap.selected { border-color: #175849; box-shadow: inset 0 0 0 1px #175849; background: #f1f7f3; }
.dd-snap-ver { font-weight: 800; color: #175849; font-family: monospace; }
.dd-snap-cat { font-weight: 700; }
.dd-snap-src { color: #50665e; }
.dd-snap .dd-hash { margin-left: auto; font-family: monospace; color: #7a8a83; font-size: 11px; }
.dd-timeline { list-style: none; margin: 0; padding: 0; border-left: 2px solid #cfdbd5; }
.dd-tl-item { display: grid; grid-template-columns: 132px 92px 1fr; gap: 8px; padding: 5px 0 5px 12px; font-size: 12.5px; line-height: 1.6; position: relative; }
.dd-tl-item::before { content: ''; position: absolute; left: -5px; top: 11px; width: 8px; height: 8px; border-radius: 50%; background: #708c70; }
.dd-tl-at { color: #7a8a83; font-family: monospace; font-size: 11.5px; }
.dd-tl-type { font-weight: 700; color: #344e40; }
.dd-tl-type[data-type='review_signed'] { color: #11633c; }
.dd-tl-type[data-type='evidence_received'] { color: #9a6700; }
.dd-tl-type[data-type='recheck_requested'] { color: #1f4e9c; }
.dd-tl-detail { color: #33443d; }

.dd-input { width: 100%; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px 10px; font: inherit; font-size: 13px; background: #fff; }
textarea.dd-input { resize: vertical; }
.dd-add-form, .dd-sign-form, .dd-recheck { display: flex; flex-direction: column; gap: 10px; }
.dd-actions { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.dd-inline-error { font-size: 12.5px; }

.dd-round-tabs { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
.dd-round-tab { border: 1px solid #9eafa4; background: #fff; border-radius: 999px; padding: 6px 14px; font-size: 12.5px; cursor: pointer; min-height: 36px; }
.dd-round-tab.active { background: #175849; border-color: #175849; color: #fff; font-weight: 700; }
.dd-round-tab.signed:not(.active) { border-color: #7fc49c; background: #f1faf5; color: #11633c; }

.dd-receipt { border: 2px solid #175849; border-radius: 12px; background: linear-gradient(180deg, #f4f9f6, #fff); padding: 16px; }
.dd-receipt-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; border-bottom: 1px dashed #9eafa4; padding-bottom: 10px; margin-bottom: 10px; }
.dd-receipt-no { font-family: 'IBM Plex Mono', monospace; font-weight: 800; font-size: 15px; color: #173c32; }
.dd-receipt-seal { background: #175849; color: #fff; border-radius: 6px; padding: 4px 12px; font-size: 12px; font-weight: 700; letter-spacing: 0.05em; }
.dd-receipt-dl { margin: 0; display: grid; grid-template-columns: 110px 1fr; gap: 8px 12px; font-size: 13px; }
.dd-receipt-dl dt { color: #50665e; font-weight: 700; }
.dd-receipt-dl dd { margin: 0; line-height: 1.7; color: #1f2e28; }
.dd-receipt-cat { display: inline-block; font-weight: 800; font-size: 15px; border-radius: 6px; padding: 1px 10px; margin-right: 8px; background: #e6ede7; color: #192e27; }
.dd-receipt-cat[data-category='电气故障'] { background: #fdf0d9; color: #9a6700; }
.dd-receipt-cat[data-category='轴承故障'] { background: #fadcd7; color: #9b1c12; }
.dd-receipt-cat[data-category='未知'] { background: #e8edf2; color: #475569; }
.dd-receipt-conclusion-text { color: #33443d; }
.dd-receipt-note { margin: 12px 0 0; padding: 10px 12px; background: #eef5f1; border-radius: 8px; font-size: 12.5px; line-height: 1.7; color: #344e40; }

.dd-sign-hint { margin: 0; font-size: 12.5px; line-height: 1.7; color: #50665e; background: #f2f5f0; border-radius: 8px; padding: 8px 12px; }
.dd-field { display: flex; flex-direction: column; gap: 5px; font-size: 12.5px; color: #50665e; font-weight: 700; }
.dd-checklist { border: 1px solid #cfdbd5; border-radius: 8px; padding: 10px 12px; background: #fbfcfb; max-height: 320px; overflow-y: auto; display: flex; flex-direction: column; gap: 6px; }
.dd-checklist-head { border-bottom: 1px solid #e2e8e4; padding-bottom: 6px; margin-bottom: 4px; }
.dd-check-all { display: flex; gap: 8px; align-items: center; font-size: 13px; font-weight: 700; color: #173c32; cursor: pointer; }
.dd-check-item { display: flex; gap: 8px; align-items: flex-start; font-size: 12.5px; line-height: 1.7; padding: 6px 8px; border-radius: 6px; cursor: pointer; }
.dd-check-item:hover { background: #f1f5f2; }
.dd-check-item.denied { background: #fdf5f4; }
.dd-check-item.confirmed { background: #f3faf6; }
.dd-check-item input { margin-top: 4px; }
.dd-check-text { color: #33443d; }
.dd-check-text .confirmed { color: #11633c; font-weight: 700; }
.dd-check-text .denied { color: #9b1c12; font-weight: 700; }
.dd-notice { margin: 0; color: #11633c; font-size: 12.5px; font-weight: 600; }
.dd-recheck { border-top: 1px dashed #cfdbd5; padding-top: 12px; margin-top: 4px; }
.dd-recheck h5 { margin: 0 0 6px; font-size: 14px; color: #1f4e9c; }
.dd-muted { font-size: 12.5px; color: #50665e; line-height: 1.7; margin: 0 0 8px; }
.dd-round-list { list-style: none; margin: 0 0 12px; padding: 0; display: flex; flex-direction: column; gap: 6px; font-size: 13px; }
.dd-round-list li { border: 1px solid #e2e8e4; border-radius: 6px; padding: 8px 10px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.dd-round-no { font-family: monospace; font-weight: 700; }
.dd-round-status { font-size: 11.5px; border-radius: 999px; padding: 1px 9px; background: #e8edf2; color: #475569; }
.dd-round-status.已确认 { background: #d8f0e2; color: #11633c; }
.dd-round-receipt { color: #50665e; font-size: 12.5px; }
.dd-goto-review { text-decoration: none; display: inline-block; }
@media (max-width: 720px) {
  .dd-drawer { width: 100vw; }
  .dd-tl-item { grid-template-columns: 1fr; gap: 2px; }
  .dd-receipt-dl { grid-template-columns: 1fr; }
  .dd-receipt-dl dt { margin-top: 4px; }
}
</style>
