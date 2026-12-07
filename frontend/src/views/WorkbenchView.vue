<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
          <th v-if="evidenceModule" data-testid="evidence-column-head">症状判定与复核</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">
            <template v-if="moduleKey === 'prediction' && column === '预测故障' && linked(row).diagnosis">
              <span class="cat-badge" :data-category="linked(row).diagnosis!.category" data-testid="prediction-category-badge">
                {{ row[column] ?? '—' }}
              </span>
              <span class="cat-conf">置信度 {{ row['置信度值'] }}</span>
              <span v-if="linked(row).classification_history && linked(row).classification_history!.length > 1" class="cat-history">
                （已随新证据更新 {{ linked(row).classification_history!.length }} 次）
              </span>
            </template>
            <template v-else-if="moduleKey === 'review' && column === '最终结论' && linked(row).receipt">
              <span class="receipt-mini" :data-category="linked(row).receipt!.conclusion_category">
                回执 {{ linked(row).receipt!.receipt_no }} · {{ linked(row).receipt!.conclusion_category }}
              </span>
              <span class="receipt-mini-conclusion">{{ row[column] }}</span>
            </template>
            <template v-else>{{ row[column] ?? '—' }}</template>
          </td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in actionsFor(row)"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
          <td v-if="evidenceModule" class="evidence-cell">
            <button
              v-if="linked(row).event_id"
              class="btn evidence-btn"
              type="button"
              :data-testid="`open-evidence-${row.id}`"
              @click="openEvidence(row)"
            >
              {{ moduleKey === 'review' ? '研判复核 / 签字回执' : '查看症状判定依据' }}
            </button>
            <span v-else class="evidence-none">无证据链</span>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + (evidenceModule ? 3 : 2)" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>

    <DiagnosisDrawer
      v-if="drawerRow"
      :key="`${moduleKey}-${drawerRow.id}`"
      :module-key="moduleKey"
      :row="drawerRow"
      @close="drawerRow = null"
      @changed="reload"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import DiagnosisDrawer from '@/components/DiagnosisDrawer.vue'
import type { LinkedRow } from '@/data/diagnosis'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})

// 诊断预测 / 人工研判两个模块挂载可复核的症状证据抽屉。
const evidenceModule = computed(() => props.moduleKey === 'prediction' || props.moduleKey === 'review')
const drawerRow = ref<EntryRow | null>(null)

function linked(row: EntryRow): LinkedRow {
  return row as unknown as LinkedRow
}

function openEvidence(row: EntryRow) {
  errorMessage.value = ''
  drawerRow.value = row
}

/** 已挂证据链的研判单，签字必须走证据抽屉（回执绑定快照），隐藏通用「研判确认」避免绕开回执。 */
function actionsFor(row: EntryRow): string[] {
  if (props.moduleKey === 'review' && linked(row).event_id) {
    return meta.actions.filter((action) => action !== '研判确认')
  }
  return meta.actions
}
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.evidence-cell {
  min-width: 168px;
}
.evidence-btn {
  min-height: 34px;
  padding: 4px 12px;
  font-size: 12.5px;
  white-space: nowrap;
  border-color: #175849;
  color: #175849;
  background: #f1f7f3;
  font-weight: 700;
}
.evidence-btn:hover {
  background: #175849;
  color: #fff;
}
.evidence-none {
  color: #94a3b8;
  font-size: 12px;
}
.cat-badge {
  display: inline-block;
  border-radius: 6px;
  padding: 2px 10px;
  font-weight: 800;
  font-size: 13px;
  background: #e8edf2;
  color: #475569;
  margin-right: 6px;
}
.cat-badge[data-category='电气故障'] {
  background: #fdf0d9;
  color: #9a6700;
}
.cat-badge[data-category='轴承故障'] {
  background: #fadcd7;
  color: #9b1c12;
}
.cat-badge[data-category='未知'] {
  background: #e8edf2;
  color: #475569;
}
.cat-conf {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 12px;
  color: #175849;
  font-weight: 700;
}
.cat-history {
  display: block;
  font-size: 11px;
  color: #9a6700;
  margin-top: 2px;
}
.receipt-mini {
  display: inline-block;
  border-radius: 6px;
  padding: 1px 8px;
  font-size: 11.5px;
  font-weight: 700;
  background: #d8f0e2;
  color: #11633c;
  margin-bottom: 2px;
}
.receipt-mini[data-category='轴承故障'] {
  background: #fadcd7;
  color: #9b1c12;
}
.receipt-mini[data-category='电气故障'] {
  background: #fdf0d9;
  color: #9a6700;
}
.receipt-mini-conclusion {
  display: block;
  font-size: 11.5px;
  color: #50665e;
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
