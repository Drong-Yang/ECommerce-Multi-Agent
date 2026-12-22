<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps({ client: { type: Object, required: true }, operationId: String })
const emit = defineEmits(['usage', 'open', 'unauthorized', 'changed', 'update:operationId'])
const samples = [
  ['咨询转内容', '分析最近客户关于耳机拆封退货的咨询，整理一份售后 Wiki 草稿，并撰写一篇面向消费者的 FAQ。'],
  ['主推决策', '面向经常出差的商务人士，应该主推 SC-PB10 还是 SC-PB27？'],
  ['决策后写作', '给重视轻便的通勤用户主推 SC-PB10 还是 SC-PB27？按结论写一篇商品文章。'],
  ['自由创作', '自由创作一则关于春日通勤的品牌故事。']
]
const roles = { history: '咨询分析', decision: '多方评议', support: '客服试聊', wiki: '售后 Wiki', faq: '消费者 FAQ', article: '商品文章', creative: '自由创作',
  product: '商品专家', customer: '用户需求', strategy: '运营策略', policy: '规则专家' }
const statuses = { preview:'待确认', running:'调度中', waiting_decision:'待裁决', dispatched:'已分派', partial:'部分失败', failed:'执行失败', interrupted:'已中断',
  queued:'排队中', waiting_human:'待人工处理', completed:'已完成', topics_generated:'待选题', text_approved:'正文已通过', select_topic:'待选题',
  review:'待审稿', review_research:'待核对资料' }
const brief = ref(''), recent = ref([]), active = ref(null), busy = ref(false), error = ref('')
const budget = ref('')
const selected = ref(''), choice = ref('')
const wiki = computed(() => active.value?.plan.tasks.some(s => s.role === 'wiki'))
const debate = computed(() => active.value?.debate)
const children = computed(() => active.value?.children || {})
const pending = computed(() => active.value?.status === 'running' || Object.values(children.value).some(c => ['running','queued'].includes(c.status)))
const labels = { mock:'模拟计划', deepseek:'DeepSeek', fallback:'规则备用计划' }
const status = code => statuses[code] || code
function references(ids) {
  return ids.map(id => '资料 ' + (debate.value.sources.findIndex(s => s.id === id) + 1)).join(' · ')
}
let timer, epoch = 0
function failed(e) {
  if (e.status === 401) emit('unauthorized')
  error.value = e.message || '读取失败，请刷新计划'
}
function accept(data) {
  active.value = data
  emit('update:operationId', data.operation_id)
  const old = recent.value.findIndex(r => r.operation_id === data.operation_id)
  if (old >= 0) recent.value[old] = data
  else recent.value.unshift(data)
}
function poll() {
  clearTimeout(timer)
  if (!pending.value) return
  const n = epoch
  timer = setTimeout(async () => {
    try {
      const result = await props.client.operation(active.value.operation_id)
      if (n !== epoch) return
      accept(result)
      if (!pending.value) emit('changed')
      poll()
    } catch (e) { if (n === epoch) failed(e) }
  }, 2200)
}
async function run(work) {
  if (busy.value) return
  const n = ++epoch
  clearTimeout(timer)
  error.value = ''
  busy.value = true
  try {
    const data = await work()
    if (n !== epoch || !data) return
    accept(data)
    selected.value = data.source?.turn_id || ''
    choice.value = ''
  } catch (e) { if (n === epoch) failed(e) }
  finally {
    if (n === epoch) { busy.value = false; poll() }
  }
}
function open(id) { return run(() => props.client.operation(id)) }
function preview() {
  if (brief.value.trim().length >= 2) run(() => props.client.previewOperation(brief.value.trim(), undefined, budget.value))
}
function execute() {
  const data = active.value
  const selection = data.status === 'waiting_decision' ? { choice: choice.value } : { turn_id: selected.value }
  run(() => props.client.executeOperation(data.operation_id, { expected_state_version: data.state_version, confirmed: true, ...selection }))
}
onMounted(() => run(async () => {
  recent.value = (await props.client.operations()).operations
  const id = props.operationId || recent.value[0]?.operation_id
  if (id) return props.client.operation(id)
}))
onBeforeUnmount(() => { epoch++; clearTimeout(timer) })
</script>

<template>
  <div class="operations">
    <div class="board">
      <form class="card" @submit.prevent="preview">
        <label for="op-brief"><strong>这次要完成什么？</strong></label>
        <p>写明目标、受众和交付物。先预览分工，确认后再执行。</p>
        <textarea id="op-brief" v-model="brief" maxlength="600" rows="3" :placeholder="samples[0][1]" required />
        <label class="budget">计划 Token 上限
          <input type="number" v-model.number="budget" min="1" step="1" max="100000000" placeholder="系统默认">
          <span>包含规划与全部子任务，留空使用系统配置</span>
        </label>
        <div class="bar">
          <button type="button" v-for="[name, sample] in samples" :key="name" @click="brief = sample">{{ name }}</button>
          <button class="primary push" :disabled="busy || brief.trim().length < 2">{{ busy ? '处理中…' : '生成协作计划' }}</button>
        </div>
      </form>
      <p v-if="error" class="warning" role="alert">{{ error }}</p>
      <section v-if="active" class="card">
        <div class="bar">
          <h2>协作计划</h2>
          <span class="tag">{{ status(active.status) }}</span>
          <button class="push" :disabled="busy" @click="open(active.operation_id)">刷新进度</button>
        </div>
        <h3>{{ active.brief }}</h3>
        <button class="usage-link" @click="emit('usage', active.operation_id)">查看模型用量<span v-if="active.token_budget"> · 上限 {{ active.token_budget.toLocaleString() }} Token</span> ↗</button>
        <p>{{ labels[active.plan.source] }} {{ active.plan.effort }} · {{ active.plan.tasks.length }} 项分工</p>
        <p v-if="active.plan.source === 'fallback'" class="warning">模型计划不可用，已按关键词拟定分工，请仔细核对后再执行。</p>
        <p v-if="active.error" role="alert" class="warning">{{ active.error }}</p>
        <ol class="steps">
          <li v-for="step in active.plan.tasks" :key="step.role">
            <strong>{{ roles[step.role] }}</strong>
            <div>{{ step.goal }}
              <template v-if="children[step.role]">
                <p v-if="children[step.role].answer">{{ children[step.role].answer }}</p>
                <p v-if="children[step.role].warning" class="warning">{{ children[step.role].warning }}</p>
                <div class="bar">
                  <span class="tag">{{ children[step.role].draft_ready ? '已生成草稿 · ' : '' }}{{ status(children[step.role].action || children[step.role].status) }}</span>
                  <button v-if="children[step.role].task_id || children[step.role].thread_id || children[step.role].session_id"
                    @click="emit('open', children[step.role])">打开{{ roles[step.role] }} ↗</button>
                </div>
              </template>
            </div>
          </li>
        </ol>
        <section v-if="active.history" class="block">
          <h3>咨询来源</h3>
          <p>本人最近 {{ active.history.sessions }} 个会话 · 匹配 {{ active.history.count }} 次提问 · 去重后 {{ active.history.unique }} 个问题</p>
          <p v-if="active.plan.keywords.length">匹配词 · {{ active.plan.keywords.join('、') }}</p>
          <template v-if="active.status === 'preview'">
            <p v-if="wiki" class="notice">请选择一条可独立说明的售后问题。确认执行后，所选咨询将作为 Wiki 与相关内容的共同来源。</p>
            <label v-for="q in active.history.questions" :key="q.turn_id" class="option">
              <input v-if="active.plan.tasks.some(t => ['faq','wiki','article'].includes(t.role))" type="radio" v-model="selected"
                :value="q.turn_id" :disabled="wiki && !q.wiki_eligible">
              {{ q.question }} · {{ q.count }} 次 {{ wiki && !q.wiki_eligible ? '（不适合作为 Wiki 来源）' : '' }}
            </label>
            <button v-if="selected && !wiki" @click="selected = ''">取消选择</button>
            <p v-if="wiki && !active.history.questions.some(q => q.wiki_eligible)" class="warning">未找到合适来源。可在客服试聊中询问「耳机拆封后能退吗？」后重新生成计划。</p>
          </template>
          <template v-else>
            <p v-for="q in active.history.questions" :key="q.turn_id">{{ q.question }} · {{ q.count }} 次 {{ q.turn_id === active.source?.turn_id ? ' · 已选为来源' : '' }}</p>
            <button v-if="active.source" @click="emit('open',active.source)">查看原始咨询 ↗</button>
          </template>
        </section>
        <section v-if="debate" class="block">
          <h3>主推决策 · {{ ({pending:'未达成共识', consensus:'一致推荐', manual:'人工裁决'})[debate.resolution] }} {{ debate.winner }}</h3>
          <div v-for="(round, index) in debate.rounds" :key="index">
            <h4>{{ index ? '第二轮 · 交叉复议' : '第一轮 · 独立评议' }}</h4>
            <div class="ballots">
              <article v-for="vote in round" :key="vote.role">
                <strong>{{ roles[vote.role] }}</strong><h3>{{ vote.choice || (vote.valid ? '弃权' : '未通过校验') }}</h3>
                <div>{{ vote.reason }}</div>
                <p v-if="vote.reply">{{ vote.reply }}</p>
                <small>{{ references(vote.ids) }}</small>
              </article>
            </div>
          </div>
          <details v-for="(s,i) in debate.sources" :key="s.id">
            <summary>资料 {{ i + 1 }} · {{ s.title }}</summary>
            <pre>{{ s.content }}</pre>
          </details>
          <div v-if="active.status === 'waiting_decision'" class="notice">
            <p>请核对原文后裁决。保留各轮意见，未裁决前暂停后续任务。</p>
            <div class="bar">
              <label v-for="sku in debate.options" :key="sku"><input type="radio" v-model="choice" :value="sku"> {{ sku }}</label>
              <button class="primary push" :disabled="busy || !choice" @click="execute">确认裁决并继续</button>
            </div>
          </div>
        </section>
        <div class="bar footer" v-if="active.status === 'preview'">
          <small>执行可能调用模型。选题、审核与发布仍由你确认。</small>
          <button class="primary push" :disabled="busy || (wiki && !selected)" @click="execute">确认并执行</button>
        </div>
        <p v-else-if="pending" role="status">正在执行，进度自动刷新。离开页面后可从最近计划继续查看。</p>
        <p v-else-if="active.status === 'dispatched'">分派已结束。请打开对应任务继续选题或审核。</p>
      </section>
    </div>
    <aside class="card">
      <h2>最近计划</h2>
      <p v-if="!recent.length">生成后会在这里保留计划和进度。</p>
      <button v-for="row in recent" :key="row.operation_id" :disabled="busy" class="recent"
        :class="{ current: row.operation_id === active?.operation_id }" @click="open(row.operation_id)">
        <span>{{ row.brief }}</span><small>{{ status(row.status) }} · {{ new Date(row.updated_at).toLocaleDateString() }}</small>
      </button>
    </aside>
  </div>
</template>

<style scoped>
.budget { display:flex; align-items:center; flex-wrap:wrap; gap:8px; margin:12px 0; font-size:13px }
.budget input { width:125px; padding:6px 8px; border:1px solid var(--line); border-radius:6px }
.budget span { color:var(--muted-ink); font-size:12px }
.usage-link { color:var(--accent); margin-bottom:6px }
.operations { display:grid; grid-template-columns:minmax(0,1fr) minmax(210px,25%); gap:20px; align-items:start; line-height:1.65; color:var(--ink); font-size:14px; overflow-wrap:anywhere }
.board { display:grid; gap:16px; min-width:0 }
.card { min-width:0; border:1px solid var(--line); background:var(--surface); border-radius:14px; padding:22px }
h2, h3, h4, p { margin:0 }
h2, form strong { font-size:17px }
h3 { font-size:16px; margin-top:12px }
h4 { margin:18px 0 9px }
p, small { color:var(--muted-ink); margin:5px 0 }
textarea, button { box-sizing:border-box; color:inherit; background:white; border:1px solid var(--line); font:inherit; border-radius:8px }
textarea { width:100%; resize:vertical; padding:12px; margin-top:9px; font-size:15px }
button { cursor:pointer; padding:6px 11px; font-size:13px }
button:disabled { opacity:.53; cursor:default }
button:enabled:hover, .current, .notice, .tag { background:var(--tint); color:var(--accent-dark) }
.primary { background:var(--accent); color:white; border-color:var(--accent); padding:8px 17px; font-weight:600; font-size:14px }
.primary:enabled:hover { background:var(--accent-dark); color:white }
.bar { display:flex; gap:8px; flex-wrap:wrap; align-items:center }
form .bar, li .bar { margin-top:9px }
.push { margin-left:auto }
.steps { margin:12px 0 0; padding:0 }
.steps li { display:grid; grid-template-columns:102px 1fr; padding:13px 0; border-top:1px solid var(--line) }
.steps strong, article strong { color:var(--accent) }
.block, .footer { border-top:1px solid var(--line); padding-top:13px; margin-top:6px }
.option { display:block; padding:8px 0 }
input { accent-color:var(--accent) }
.tag { font-size:12px; padding:3px 9px; border-radius:20px }
.notice, .warning { border-radius:8px; padding:10px 13px; margin:12px 0 }
.warning { color:#834614; background:#fff3e2 }
aside { max-height:75vh; overflow:auto }
.recent { padding:12px; margin-top:9px; width:100%; text-align:left }
.recent span { display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; margin-bottom:4px }
.ballots { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(175px,100%),1fr)); gap:10px; margin-bottom:16px }
article { padding:13px; border:1px solid var(--line); border-radius:10px }
article h3 { margin:4px 0 }
summary { cursor:pointer; padding:5px 0; color:var(--accent-dark) }
pre { white-space:pre-wrap; font:inherit }
@media(max-width:980px) { .operations { grid-template-columns:1fr } aside { max-height:320px } }
@media(max-width:540px) { .card { padding:15px } .steps li { grid-template-columns:1fr; gap:5px } }
</style>
