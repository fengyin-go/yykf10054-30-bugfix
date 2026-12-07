<template>
  <section class="lab-page" data-testid="diagnosis-lab">
    <header class="page-head">
      <div>
        <h2>诊断分析台（否认感知）</h2>
        <p class="page-desc">
          粘贴一个或多个文本来源，本地引擎逐句抽取症状并判定确认/否认；被否认的症状只留痕、不参与故障计分，
          每个症状都可回查到来源与原句。
        </p>
      </div>
    </header>

    <div class="lab-presets">
      <button class="btn" type="button" data-testid="preset-neg" @click="loadPreset('neg')">
        填入：纯否定输入（期望未知）
      </button>
      <button class="btn" type="button" data-testid="preset-mix" @click="loadPreset('mix')">
        填入：否定 + 绝缘（期望电气故障）
      </button>
      <button class="btn ghost" type="button" @click="addSource">新增一个来源</button>
    </div>

    <form class="lab-sources" @submit.prevent="run">
      <div v-for="(source, index) in sources" :key="index" class="lab-source-card">
        <div class="lab-source-head">
          <input v-model="source.name" class="lab-name-input" :data-testid="`source-name-${index}`"
                 :placeholder="`来源 ${index + 1} 名称（如：初诊诊断文本）`" />
          <button v-if="sources.length > 1" class="link lab-remove" type="button"
                  :data-testid="`remove-source-${index}`" @click="sources.splice(index, 1)">移除</button>
        </div>
        <textarea v-model="source.text" rows="4" class="lab-text" :data-testid="`source-text-${index}`"
                  placeholder="输入诊断文本，例如：本次检查明确否认振动异常……"></textarea>
      </div>
      <div class="lab-run-row">
        <button class="btn primary" type="submit" data-testid="run-analyze" :disabled="running">
          {{ running ? '分析中…' : '运行症状判定与分类' }}
        </button>
        <span v-if="error" class="error-text" data-testid="lab-error">{{ error }}</span>
      </div>
    </form>

    <div v-if="result" class="lab-result" data-testid="lab-result">
      <section class="lab-banner" :data-category="result.category">
        <div class="lab-banner-row">
          <span class="lab-cat" data-testid="lab-category">{{ result.category }}</span>
          <span class="lab-conf">置信度 {{ (result.confidence * 100).toFixed(0) }}%</span>
          <span class="lab-basis">{{ basisLabel(result.basis) }}</span>
        </div>
        <p class="lab-reason" data-testid="lab-reason">{{ result.reason }}</p>
        <p class="lab-hash">证据指纹 <code>{{ result.evidence_hash }}</code></p>
      </section>

      <div class="lab-breakdown">
        <article v-for="item in result.breakdown" :key="item.category" class="lab-break-card">
          <h4>{{ item.category }}</h4>
          <p>确认贡献 <strong>{{ item.confirmed }}</strong> 项 ｜ 被否认 <strong>{{ item.denied }}</strong> 项</p>
        </article>
      </div>

      <h3 class="lab-findings-title">逐句症状判定（{{ result.findings.length }} 项）</h3>
      <div v-for="src in result.sources" :key="src.source_id" class="lab-source-result">
        <h4>来源：{{ src.name }} <code>{{ src.source_id }}</code></h4>
        <ul class="lab-findings">
          <li v-for="f in src.findings" :key="f.finding_id" class="lab-finding" :class="f.polarity"
              :data-testid="`lab-finding-${f.finding_id}`">
            <div class="lab-finding-line">
              <strong>{{ f.symptom }}</strong>
              <span class="lab-tag">{{ f.category }}</span>
              <span class="lab-polarity" :class="f.polarity">
                {{ f.polarity === 'confirmed' ? '确认 · 计入贡献' : `否认（${f.negation_cue || '否定'}）· 排除贡献` }}
              </span>
            </div>
            <div class="lab-sentence">第 {{ f.sentence_index }} 句原文：{{ f.sentence }}</div>
          </li>
          <li v-if="!src.findings.length" class="lab-no-finding">该来源未命中症状词。</li>
        </ul>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'

import { analyzeSources } from '@/api/diagnosis'
import type { DiagnosisResult, SourceInput } from '@/data/diagnosis'

const PURE_NEGATION =
  '本次诊断未见振动异常，振动幅值与频谱均在正常范围内，未发现轴承磨损、异响或游隙超标。'

interface LabSource extends SourceInput {
  name: string
  text: string
}

const sources = ref<LabSource[]>([{ name: '纯否定输入', text: PURE_NEGATION }])
const result = ref<DiagnosisResult | null>(null)
const running = ref(false)
const error = ref('')

function loadPreset(kind: 'neg' | 'mix') {
  if (kind === 'neg') {
    sources.value = [{ source_id: 'PRESET-NEG', name: '纯否定输入', text: PURE_NEGATION }]
  } else {
    // 第一份来源明确否认振动；第二份来源是没有被否认的绝缘症状，
    // 聚合后应判为电气故障，且被否认的振动不计贡献。
    sources.value = [
      {
        source_id: 'PRESET-NEG',
        name: '否认振动的诊断文本',
        text: '本次诊断未见振动异常，振动幅值在正常区间。',
      },
      {
        source_id: 'PRESET-INS',
        name: '绝缘症状补充来源',
        text: '另发现定子绝缘电阻下降，绝缘老化并伴随一次跳闸，存在短路风险。',
      },
    ]
  }
  result.value = null
  error.value = ''
}

function addSource() {
  sources.value.push({ name: `来源 ${sources.value.length + 1}`, text: '' })
}

function basisLabel(basis: string): string {
  const map: Record<string, string> = {
    confirmed_symptoms: '有确认症状支撑',
    denied_only: '仅见否认症状 → 未知',
    no_keyword: '未命中症状词 → 未知',
  }
  return map[basis] ?? basis
}

async function run() {
  error.value = ''
  result.value = null
  const payload = sources.value
    .map((s, i) => ({
      source_id: s.source_id || `LAB-SRC-${i + 1}`,
      name: s.name || `来源 ${i + 1}`,
      text: s.text,
    }))
    .filter((s) => s.text.trim())
  if (!payload.length) {
    error.value = '请至少填写一段诊断文本'
    return
  }
  running.value = true
  try {
    result.value = await analyzeSources(payload)
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '分析失败'
  } finally {
    running.value = false
  }
}
</script>

<style scoped>
.lab-page { display: flex; flex-direction: column; gap: 14px; }
.lab-presets { display: flex; gap: 10px; flex-wrap: wrap; }
.lab-sources { display: flex; flex-direction: column; gap: 12px; }
.lab-source-card { background: #fff; border: 1px solid var(--border, #cfdbd5); border-radius: 10px; padding: 12px; display: flex; flex-direction: column; gap: 8px; }
.lab-source-head { display: flex; gap: 10px; align-items: center; }
.lab-name-input { flex: 1; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px 10px; font: inherit; font-size: 13px; }
.lab-remove { white-space: nowrap; }
.lab-text { width: 100%; border: 1px solid #9eafa4; border-radius: 6px; padding: 10px; font: inherit; font-size: 13px; line-height: 1.7; resize: vertical; box-sizing: border-box; }
.lab-run-row { display: flex; gap: 12px; align-items: center; }
.lab-result { display: flex; flex-direction: column; gap: 14px; }
.lab-banner { background: #fff; border: 1px solid #cfdbd5; border-left: 6px solid #64748b; border-radius: 10px; padding: 16px; }
.lab-banner[data-category='电气故障'] { border-left-color: #b7791f; }
.lab-banner[data-category='轴承故障'] { border-left-color: #b42318; }
.lab-banner[data-category='未知'] { border-left-color: #64748b; }
.lab-banner-row { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
.lab-cat { font-size: 26px; font-weight: 800; color: #192e27; }
.lab-conf { font-family: monospace; font-weight: 700; color: #175849; }
.lab-basis { font-size: 12px; background: #e6ede7; color: #344e40; border-radius: 999px; padding: 2px 10px; }
.lab-reason { margin: 8px 0; font-size: 13px; line-height: 1.8; color: #33443d; }
.lab-hash { margin: 0; font-size: 12px; color: #50665e; word-break: break-all; }
.lab-breakdown { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; }
.lab-break-card { background: #fff; border: 1px solid #cfdbd5; border-radius: 10px; padding: 12px 14px; }
.lab-break-card h4 { margin: 0 0 6px; font-size: 14px; }
.lab-break-card p { margin: 0; font-size: 13px; color: #50665e; }
.lab-findings-title { margin: 4px 0 0; font-size: 16px; }
.lab-source-result { background: #fff; border: 1px solid #cfdbd5; border-radius: 10px; padding: 14px 16px; }
.lab-source-result h4 { margin: 0 0 10px; font-size: 14px; }
.lab-source-result code { font-size: 11.5px; background: #e6ede7; border-radius: 4px; padding: 1px 6px; margin-left: 6px; }
.lab-findings { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.lab-finding { border: 1px solid #e2e8e4; border-radius: 8px; padding: 8px 12px; }
.lab-finding.confirmed { border-color: #bfe0cd; background: #f3faf6; }
.lab-finding.denied { border-color: #f0c9c4; background: #fdf5f4; }
.lab-finding-line { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.lab-tag { font-size: 11.5px; background: #173c32; color: #fff; border-radius: 4px; padding: 1px 8px; }
.lab-polarity { font-size: 12px; font-weight: 700; border-radius: 999px; padding: 2px 10px; }
.lab-polarity.confirmed { background: #d8f0e2; color: #11633c; }
.lab-polarity.denied { background: #fadcd7; color: #9b1c12; }
.lab-sentence { margin-top: 5px; font-size: 12.5px; line-height: 1.7; color: #44544d; }
.lab-no-finding { color: #94a3b8; font-size: 12.5px; }
</style>
