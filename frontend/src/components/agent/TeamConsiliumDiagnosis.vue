<template>
  <section v-if="diagnosis?.enabled || (diagnosis && diagnosis.status !== 'IDLE')" class="diagnosis" aria-label="Consilium 诊断">
    <h3>Consilium 只读诊断</h3>
    <p v-if="diagnosis.targetUnit">目标服务 <code>{{ diagnosis.targetUnit }}</code></p>
    <p aria-live="polite">{{ labels[diagnosis.status] || diagnosis.status }}</p>
    <el-button v-if="diagnosis.enabled && startable.has(diagnosis.status)" :loading="busy" @click="act(startTeamConsilium)">发起诊断</el-button>
    <el-button v-if="isActive" :loading="busy" @click="act(cancelTeamConsilium)">停止跟踪</el-button>
    <template v-if="result">
      <p>{{ result.summary }}</p>
      <p>执行策略 {{ result.mode || '—' }} · {{ result.needs_human_review ? '需要人工复核' : '已生成诊断结论' }}</p>
      <div v-if="result.evidence_refs?.length" class="evidence-links">
        <el-button v-for="id in result.evidence_refs" :key="id" link type="primary" @click="openEvidence(id)">查看证据 {{ id }}</el-button>
      </div>
      <details v-for="item in evidence" :key="item.id" :ref="element => setEvidenceRef(item.id, element)">
        <summary>证据 {{ item.id }} · {{ item.source_scope || item.role }}</summary>
        <pre>{{ JSON.stringify(item.facts, null, 2) }}</pre>
      </details>
      <details v-if="reviews.length">
        <summary>角色复核记录（{{ reviews.length }}）</summary>
        <ul><li v-for="message in reviews" :key="message.message_id">
          {{ message.from_role }} → {{ message.to_role }} · {{ message.summary || message.question || message.type }}
        </li></ul>
      </details>
      <el-button link type="primary" @click="downloadAudit">下载诊断审计</el-button>
      <el-button v-if="canRequestPlan" type="primary" :loading="planning" @click="emit('request-plan', diagnosis.audit.run_id)">
        采纳诊断并生成预案
      </el-button>
    </template>
    <p v-if="connectionIssue">暂时无法读取诊断状态，正在重试。</p>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { cancelTeamConsilium, getTeamConsilium, startTeamConsilium } from '../../api'

const props = defineProps({ runId: { type: String, required: true }, planAvailable: Boolean, planning: Boolean })
const emit = defineEmits(['request-plan'])
const diagnosis = ref(null)
const busy = ref(false)
const connectionIssue = ref(false)
const active = new Set(['STARTING', 'RUNNING'])
const startable = new Set(['IDLE', 'UNAVAILABLE', 'BUSY', 'TIMED_OUT', 'CANCELLED', 'FAILED'])
const labels = {
  IDLE: '可发起只读诊断',
  STARTING: '正在连接诊断服务',
  RUNNING: '正在采集和分析证据',
  COMPLETED: '诊断已归档',
  UNAVAILABLE: '诊断服务暂不可用，可以稍后重试',
  BUSY: '诊断服务正在处理其他请求，可以稍后重试',
  TIMED_OUT: '等待诊断结果超时，可以稍后重试',
  CANCELLED: '已停止跟踪。远端只读任务可能仍在收尾。',
  FAILED: '诊断未生成通过校验的结果，可以稍后重试'
}
const isActive = computed(() => active.has(diagnosis.value?.status))
const result = computed(() => diagnosis.value?.audit?.report?.final)
const canRequestPlan = computed(() => props.planAvailable && diagnosis.value?.enabled
  && result.value?.cause_status === 'supported' && result.value?.observed_target?.status === 'failed'
  && result.value?.needs_human_review === false && result.value?.evidence_refs?.length)
const events = computed(() => diagnosis.value?.audit?.events || [])
const evidence = computed(() => events.value.filter(event => event.evidence).map(event => event.evidence))
const reviews = computed(() => events.value.filter(event => event.message).map(event => event.message))
const evidenceRefs = new Map()
let timer, request
let disposed = false
let failures = 0

function schedule (ms) {
  clearTimeout(timer)
  if (!disposed) timer = setTimeout(load, ms)
}
async function load () {
  if (disposed) return
  request?.abort()
  request = new AbortController()
  const signal = request.signal
  try {
    const value = await getTeamConsilium(props.runId, signal)
    if (disposed || signal.aborted) return
    diagnosis.value = value
    failures = 0
    connectionIssue.value = false
    if (isActive.value) schedule(2000)
  } catch (error) {
    if (disposed || signal.aborted) return
    if (diagnosis.value) connectionIssue.value = true
    if (++failures <= 3) schedule(5000)
  }
}
async function act (action) {
  if (busy.value) return
  busy.value = true
  clearTimeout(timer)
  request?.abort()
  try {
    const value = await action(props.runId)
    if (disposed) return
    diagnosis.value = value
    connectionIssue.value = false
    if (isActive.value) schedule(1500)
  } catch {
    if (!disposed) await load()
  } finally {
    busy.value = false
  }
}
function setEvidenceRef (id, element) {
  if (element) evidenceRefs.set(id, element)
  else evidenceRefs.delete(id)
}
function openEvidence (id) {
  const element = evidenceRefs.get(id)
  if (element) {
    element.open = true
    element.scrollIntoView({ block: 'nearest' })
  }
}
function downloadAudit () {
  const audit = diagnosis.value.audit
  const url = URL.createObjectURL(new Blob([JSON.stringify(audit, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = `consilium-${audit.run_id}.json`
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
onMounted(load)
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(timer)
  request?.abort()
})
</script>

<style scoped>
.diagnosis { margin-block: 1.25rem; padding: 1rem; border: 1px solid var(--el-border-color); border-radius: 6px; overflow-wrap: anywhere; }
.diagnosis h3 { margin-top: 0; }
.evidence-links { display: flex; flex-wrap: wrap; gap: .5rem; margin-block: .5rem; }
details { margin-block: .5rem; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 22rem; overflow: auto; }
</style>
