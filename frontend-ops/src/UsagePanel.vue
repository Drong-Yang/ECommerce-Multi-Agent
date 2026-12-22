<script setup>
import { computed, onMounted, ref } from 'vue'

const props = defineProps({ client: Object, trace: String })
const emit = defineEmits(['unauthorized'])
const data = ref(null), selected = ref(props.trace || ''), single = ref(!!props.trace)
const loading = ref(false), error = ref('')
const roles = { operation_plan: '运营规划', content_plan: '内容规划', research_product: '商品研究', research_policy: '规则研究',
  replan: '定向补查', debate_product: '商品评议', debate_policy: '规则评议', debate_customer: '用户评议', debate_strategy: '运营评议',
  support: '知识库答复', intent: '追问判断', gap: '知识补答', topics: '选题', writer: '写作', reviewer: '质检', wiki: 'Wiki 草稿', visual_points: '配图要点' }
const states = { pending: '执行中', blocked: '已拦截', failed: '调用失败', ok: '已完成', cancelled: '已取消' }
const efforts = { off: '关闭', low: '低', high: '高', max: '最高' }
const active = computed(() => data.value?.reports.find(r => r.trace_id === selected.value))
const fmt = n => n == null ? '—' : Number(n).toLocaleString('zh-CN')
const cost = n => n == null ? '—' : '¥' + n.toFixed(8).replace(/0{1,6}$/, '')
const when = s => s ? new Date(s).toLocaleString('zh-CN', { hour12: false }) : ''
async function refresh(all = false) {
  loading.value = true
  error.value = ''
  try {
    if (all) single.value = false
    data.value = await props.client.usage(single.value ? props.trace : '')
    if (!active.value) selected.value = data.value.reports[0]?.trace_id || ''
  } catch (e) {
    if (e.status === 401) emit('unauthorized')
    error.value = '暂时无法获取用量，请稍后重试。'
  } finally { loading.value = false }
}
onMounted(() => refresh())
</script>

<template>
  <section class="usage surface">
    <div class="toolbar">
      <h2>{{ single ? '本次协作计划' : '近期调用' }}</h2>
      <button v-if="single" class="text-button" :disabled="loading" @click="refresh(true)">查看全部近期记录</button>
      <button class="secondary" :disabled="loading" @click="refresh()">{{ loading ? '读取中…' : '刷新用量' }}</button>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <template v-if="data">
      <p>{{ data.model }} · 每个计划、独立任务或会话默认上限 {{ fmt(data.token_limit) }} Token。当前账号可查最近 30 组调用。</p>
      <p v-if="data.mode === 'mock'" class="notice">当前为模拟模式，不产生模型账单。历史真实调用仍可查看。</p>
      <select v-if="!single && active" aria-label="选择调用记录" v-model="selected">
        <option v-for="r in data.reports" :key="r.trace_id" :value="r.trace_id">
          {{ when(r.calls[0]?.started) }} · {{ roles[r.calls[0]?.role] }} · {{ r.trace_id.slice(-10) }}
        </option>
      </select>
      <template v-if="active">
        <div class="stats">
          <div><small>已确认 Token</small><b>{{ fmt(active.total_tokens) }}</b></div>
          <div><small>费用估算</small><b>{{ cost(active.estimated_cny) }}</b></div>
          <div><small>调用中预留</small><b>{{ fmt(active.reserved) }}</b></div>
          <div><small>预算剩余</small><b>{{ fmt(active.remaining) }}</b></div>
        </div>
        <progress :max="active.token_limit" :value="active.charged + active.reserved" aria-label="已占用预算"></progress>
        <p>预算占用 {{ fmt(active.charged + active.reserved) }} / {{ fmt(active.token_limit) }} · 输入 {{ fmt(active.input_tokens) }}（缓存命中 {{ fmt(active.cached_tokens) }}） · 输出 {{ fmt(active.output_tokens) }}</p>
        <p v-if="active.blocked" class="warn">已拦截 {{ active.blocked }} 次超预算请求。请检查已有结果，缩小任务范围后重新规划。</p>
        <p v-if="active.unknown" class="warn">{{ active.unknown }} 次调用缺少用量回执，仍占用预留额度，未计入确认费用。</p>
        <p class="trace">追踪编号 {{ active.trace_id }}</p>
        <div class="scroll" v-if="active.calls.length">
          <table>
            <thead><tr><th>岗位 / 任务尾号</th><th>状态</th><th>推理</th><th>输入</th><th>输出</th><th>预留</th><th>耗时 ms</th><th>估算费用</th></tr></thead>
            <tbody><tr v-for="c in active.calls" :key="c.id">
              <td :title="c.task_id">{{ roles[c.role] || c.role }} <small>{{ c.task_id.slice(-6) }}</small></td>
              <td>{{ states[c.status] }}{{ c.source === 'unknown' ? ' · 待核对' : '' }}</td><td>{{ efforts[c.effort] }}</td>
              <td>{{ fmt(c.input_tokens) }}</td><td>{{ fmt(c.output_tokens) }}</td><td>{{ fmt(c.reserved) }}</td>
              <td>{{ fmt(c.duration_ms) }}</td><td>{{ cost(c.cost_cny) }}</td>
            </tr></tbody>
          </table>
        </div>
      </template>
      <p class="empty" v-if="!active?.calls.length">暂无真实模型调用。模拟生成、规则回复和直接命中已审 Wiki 均不会产生模型用量。</p>
      <details>
        <summary>各岗位的推理强度与计费说明</summary>
        <div class="policies"><span v-for="(v,k) in data.roles" :key="k">{{ roles[k] }} · {{ efforts[v] }}</span></div>
        <p>预留量按输入字节、消息开销和输出上限计算。费用按服务端配置的缓存命中、未命中和输出单价估算，默认使用高峰价。仅统计文字模型，不含向量化、通话和图像服务。实际扣费以服务商账单为准。</p>
      </details>
    </template>
  </section>
</template>

<style scoped>
.usage { padding:24px; min-width:0; font-size:14px; font-variant-numeric:tabular-nums }
.toolbar { display:flex; flex-wrap:wrap; gap:12px; align-items:center }
.toolbar h2 { margin-right:auto; font-size:18px }
p { color:var(--muted-ink); font-size:13px; line-height:1.7; margin:10px 0 }
select { max-width:100%; padding:9px; border:1px solid var(--line); border-radius:7px; color:var(--ink) }
.notice, .warn, .empty { padding:12px; background:var(--tint); border-radius:8px }
.warn { background:#fff5e3; color:#835116 }
.stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(155px,1fr)); gap:18px; margin:22px 0 10px }
small { color:var(--muted-ink) }
b { display:block; font-size:21px; color:var(--ink); margin-top:5px }
progress { width:100%; height:10px; accent-color:var(--accent) }
.trace { overflow-wrap:anywhere; font-size:12px }
.scroll { overflow:auto }
table { width:100%; border-collapse:collapse; white-space:nowrap; font-size:13px }
td, th { padding:11px 8px; text-align:right; border-bottom:1px solid var(--line) }
td:first-child, th:first-child { text-align:left }
th { background:#f4f7f5 }
details { margin-top:20px }
summary { cursor:pointer; color:var(--accent); font-weight:600 }
.policies { display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr)); margin:14px 0; gap:10px; font-size:13px }
</style>
