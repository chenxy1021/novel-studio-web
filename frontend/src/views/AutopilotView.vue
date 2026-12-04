<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Button, Card, EmptyState, Tag } from '@/design'
import PageHeader from '@/components/PageHeader.vue'
import StatTile from '@/components/StatTile.vue'
import { useStudio } from '@/stores/studio'
import {
  fetchAutopilotStatus,
  fetchChapterPrecheck,
  fetchMemoryCoverage,
  fetchRecallPreview,
  pauseAutopilot,
  pinMemoryRecall,
  rebuildMemoryIndex,
  resumeAutopilot,
  startAutopilot,
  stopAutopilot,
  type AutopilotStatus,
  type MemoryCoverageRibbon,
  type PrecheckResult,
  type RecallPreview,
} from '@/api/autopilot'

const studio = useStudio()
const router = useRouter()

const status = ref<AutopilotStatus | null>(null)
const precheck = ref<PrecheckResult | null>(null)
const coverage = ref<MemoryCoverageRibbon | null>(null)
const recall = ref<RecallPreview | null>(null)
const busy = ref(false)
const indexBusy = ref(false)
const error = ref('')

const fromChapter = ref(1)
const toChapter = ref(10)
const maxRepairs = ref(2)
const pauseOnGate = ref(true)
const autoArchiveNormal = ref(true)
const overwrite = ref(false)
const recallChapter = ref(1)

let pollTimer: ReturnType<typeof setInterval> | undefined

const dir = computed(() => studio.book?.dir ?? '')
const job = computed(() => status.value?.job ?? null)
const running = computed(() => Boolean(status.value?.running || job.value?.status === 'running'))
const humanQueue = computed(() => status.value?.humanQueue ?? [])
const targetChapters = computed(() => studio.book?.targetChapters || 100)

const jobTone = computed(() => {
  const s = job.value?.status
  if (s === 'running') return 'info'
  if (s === 'completed') return 'ok'
  if (s === 'waiting_human' || s === 'failed') return 'warn'
  return 'neutral'
})

const jobLabel = computed(() => {
  const map: Record<string, string> = {
    running: '后台运行中',
    paused: '已暂停',
    waiting_human: '等待人工拍板',
    completed: '本批托管完成',
    stopped: '已停止',
    failed: '运行异常',
  }
  return job.value ? map[job.value.status] ?? job.value.status : '待命'
})

const PIPELINE_STAGES = [
  { key: 'outline', label: '生成细纲', match: ['细纲'] },
  { key: 'precheck', label: '写前预检', match: ['预检', '滚动'] },
  { key: 'prose', label: '正文生成', match: ['正文'] },
  { key: 'check', label: '确定性体检', match: ['体检'] },
  { key: 'repair', label: '自愈改写', match: ['自愈'] },
  { key: 'archive', label: '自动存档', match: ['存档', '人工'] },
]

const activeStageIdx = computed(() => {
  if (!job.value) return -1
  const cur = job.value.chapters.find((c) => c.chapter === job.value?.currentChapter)
  const st = cur?.stage || ''
  const idx = PIPELINE_STAGES.findIndex((s) => s.match.some((m) => st.includes(m)))
  return idx >= 0 ? idx : (job.value.status === 'completed' ? PIPELINE_STAGES.length - 1 : 0)
})

function syncDefaults() {
  const next = Math.max(1, studio.nextNumber || 1)
  fromChapter.value = next
  toChapter.value = Math.min(next + 9, targetChapters.value || next + 9)
  recallChapter.value = next
}

async function loadAll() {
  if (!dir.value) return
  try {
    const [st, cov] = await Promise.all([
      fetchAutopilotStatus(dir.value),
      fetchMemoryCoverage(dir.value, studio.nextNumber || 1),
    ])
    status.value = st
    coverage.value = cov
    const next = studio.nextNumber || 1
    precheck.value = await fetchChapterPrecheck(dir.value, next).catch(() => null)
    recall.value = await fetchRecallPreview(dir.value, recallChapter.value || next).catch(() => null)
    error.value = ''
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  }
}

async function pollStatus() {
  if (!dir.value) return
  try {
    status.value = await fetchAutopilotStatus(dir.value)
    if (!status.value.running && pollTimer) {
      clearInterval(pollTimer)
      pollTimer = undefined
      void studio.reload()
    }
  } catch {
    // 静默忽略单次轮询网络抖动
  }
}

function ensurePolling() {
  if (pollTimer) return
  pollTimer = setInterval(pollStatus, 2500)
}

async function onStart() {
  if (!dir.value) return
  busy.value = true
  error.value = ''
  try {
    await startAutopilot(dir.value, {
      fromChapter: fromChapter.value,
      toChapter: toChapter.value,
      maxRepairs: maxRepairs.value,
      pauseOnGate: pauseOnGate.value,
      autoArchiveNormal: autoArchiveNormal.value,
      overwrite: overwrite.value,
    })
    studio.toast(`已启动后台托管：第 ${fromChapter.value}–${toChapter.value} 章`, 'ok')
    await loadAll()
    ensurePolling()
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    busy.value = false
  }
}

async function onPause() {
  if (!dir.value) return
  busy.value = true
  try {
    status.value = await pauseAutopilot(dir.value)
    studio.toast('已安排在当前步骤完成后暂停', 'info')
  } finally {
    busy.value = false
  }
}

async function onResume() {
  if (!dir.value) return
  busy.value = true
  error.value = ''
  try {
    await resumeAutopilot(dir.value)
    studio.toast('已恢复后台托管', 'ok')
    await loadAll()
    ensurePolling()
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    busy.value = false
  }
}

async function onStop() {
  if (!dir.value) return
  busy.value = true
  try {
    status.value = await stopAutopilot(dir.value)
    studio.toast('已停止托管任务', 'info')
  } finally {
    busy.value = false
  }
}

async function onRebuildIndex() {
  if (!dir.value) return
  indexBusy.value = true
  try {
    const res = await rebuildMemoryIndex(dir.value)
    studio.toast(`L3 索引已重建：${res.docs} 条文档 · ${res.entities} 个实体（${res.elapsedMs}ms）`, 'ok')
    await loadAll()
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    indexBusy.value = false
  }
}

async function onPreviewRecall() {
  if (!dir.value) return
  recall.value = await fetchRecallPreview(dir.value, recallChapter.value).catch(() => null)
}

async function onTogglePin(refChapter: number, pin: boolean | null) {
  if (!dir.value) return
  await pinMemoryRecall(dir.value, recallChapter.value, refChapter, pin)
  await onPreviewRecall()
}

function setBatch(count: number) {
  const next = Math.max(1, studio.nextNumber || 1)
  fromChapter.value = next
  toChapter.value = Math.min(next + count - 1, targetChapters.value || next + count - 1)
}

function openChapter(n: number) {
  void router.push({ name: 'progress', query: { chapter: String(n) } })
}

async function approveNow(n: number) {
  await studio.archive(n)
  await loadAll()
}

function rowTone(s: string) {
  if (s === 'archived') return 'ok'
  if (s === 'running') return 'info'
  if (s === 'waiting_human' || s === 'failed') return 'warn'
  return 'neutral'
}

function rowLabel(s: string) {
  const m: Record<string, string> = {
    queued: '排队',
    running: '进行中',
    archived: '已自动存档',
    waiting_human: '待你拍板',
    skipped: '已跳过',
    failed: '失败',
  }
  return m[s] ?? s
}

onMounted(async () => {
  syncDefaults()
  await loadAll()
  if (running.value) ensurePolling()
})

watch(dir, async () => {
  syncDefaults()
  await loadAll()
})

onBeforeUnmount(() => {
  if (pollTimer) clearInterval(pollTimer)
})
</script>

<template>
  <div class="ap ns-page">
    <PageHeader
      eyebrow="Autopilot · 1000 章防吃书"
      title="托管控制台"
      desc="选题与关键节点由你拍板，普通推进章由后端无人值守完成「细纲 → 正文 → 体检 → 自愈改写 → 自动存档」，关闭网页不中断。"
    >
      <Tag :tone="jobTone" dot>{{ jobLabel }}</Tag>
      <Button v-if="running" size="sm" variant="secondary" :disabled="busy" @click="onPause">暂停</Button>
      <Button
        v-if="job && (job.status === 'paused' || job.status === 'waiting_human')"
        size="sm"
        variant="pink"
        :disabled="busy"
        @click="onResume"
      >
        继续托管
      </Button>
      <Button
        v-if="running || job?.status === 'paused' || job?.status === 'waiting_human'"
        size="sm"
        variant="ghost"
        :disabled="busy"
        @click="onStop"
      >
        停止
      </Button>
    </PageHeader>

    <p v-if="error" class="ap__err" role="alert">{{ error }}</p>

    <!-- 顶部 Hero：与今日页一致的纸张 × 墨色 × 品红主按钮 -->
    <section class="ap-hero">
      <div class="ap-hero__main">
        <div class="ap-hero__meta">
          <span class="ap-hero__badge">无人值守流水线</span>
          <span class="ap-hero__dot" />
          <span>{{ studio.book?.title || '未选书' }} · {{ studio.book?.genre || '长篇连载' }}</span>
        </div>
        <h2 class="ap-hero__title">
          {{ running ? `正在后台托管第 ${job?.currentChapter} 章` : `准备托管第 ${fromChapter}–${toChapter} 章` }}
        </h2>
        <p class="ap-hero__desc">
          普通推进章体检全绿后自动存档并回写记忆；遇到卷末、核心伏笔回收、核心人物生死或自愈仍卡住的章，会自动停在右侧「待你拍板」。
        </p>
        <div class="ap-hero__actions">
          <Button variant="pink" :disabled="busy || running" @click="onStart">
            {{ running ? `正在后台托管第 ${job?.currentChapter} 章…` : `启动托管（第 ${fromChapter}–${toChapter} 章）` }}
          </Button>
          <Button size="sm" variant="secondary" :disabled="running" @click="setBatch(10)">托管 10 章</Button>
          <Button size="sm" variant="ghost" :disabled="running" @click="setBatch(30)">托管 30 章</Button>
        </div>
      </div>

      <div class="ap-hero__side">
        <div class="ap-range">
          <label class="ap-field">
            <span>起始章</span>
            <input v-model.number="fromChapter" type="number" min="1" :max="targetChapters" />
          </label>
          <label class="ap-field">
            <span>结束章</span>
            <input v-model.number="toChapter" type="number" min="fromChapter" :max="targetChapters" />
          </label>
          <label class="ap-field">
            <span>自愈上限</span>
            <input v-model.number="maxRepairs" type="number" min="0" max="3" />
          </label>
        </div>
        <div class="ap-checks">
          <label class="ap-check">
            <input v-model="autoArchiveNormal" type="checkbox" />
            <span>普通章体检全绿后自动存档并回写记忆</span>
          </label>
          <label class="ap-check">
            <input v-model="pauseOnGate" type="checkbox" />
            <span>关键节点（卷末 / 核心伏笔 / 核心人物生死）自动暂停等人审</span>
          </label>
          <label class="ap-check">
            <input v-model="overwrite" type="checkbox" />
            <span>覆盖已有正文（旧稿进废章）</span>
          </label>
        </div>
      </div>
    </section>

    <!-- 4 格统计条：与今日页 StatTile 完全统一 -->
    <div v-if="coverage" class="ns-grid-4 ap__stats">
      <StatTile
        tone="pink"
        label="详细记忆窗口"
        :value="String(coverage.counts.detail)"
        unit="章"
        :note="`最近 ${Math.min(8, coverage.counts.detail)} 章完整摘要`"
      />
      <StatTile
        label="一句摘要窗口"
        :value="String(coverage.counts.oneLine)"
        unit="章"
        note="前 80 章一章一句"
      />
      <StatTile
        label="L3 远章池"
        :value="String(coverage.counts.volume)"
        unit="章"
        note="超过 88 章自动按实体召回"
      />
      <StatTile
        :tone="humanQueue.length ? 'gold' : 'plain'"
        label="待你拍板"
        :value="String(humanQueue.length)"
        unit="章"
        :note="humanQueue.length ? '关键节点或异常章' : '当前无需人工介入'"
      />
    </div>

    <div class="ns-grid-2-1">
      <!-- 左栏：后台流水线进度 -->
      <div class="ns-stack">
        <Card
          eyebrow="Pipeline"
          title="后台流水线进度"
          :desc="job ? `任务 #${job.id} · 第 ${job.fromChapter}–${job.toChapter} 章` : '持久化在 SQLite，关闭浏览器不影响推进'"
        >
          <div class="ap-track" :class="{ 'ap-track--live': running }">
            <div
              v-for="(st, idx) in PIPELINE_STAGES"
              :key="st.key"
              class="ap-track__step"
              :class="{
                'ap-track__step--done': activeStageIdx > idx || job?.status === 'completed',
                'ap-track__step--active': running && activeStageIdx === idx,
              }"
            >
              <span class="ap-track__dot" />
              <span class="ap-track__label">{{ st.label }}</span>
            </div>
          </div>

          <EmptyState
            v-if="!job"
            title="还没有运行中的托管任务"
            description="在上方选好章节范围后点击「启动托管」，后端会逐章推进并实时记录每章的自愈与门禁结果。"
          />
          <div v-else class="ap__list">
            <p v-if="job.note" class="ap__note">{{ job.note }}</p>
            <div v-for="row in job.chapters" :key="row.chapter" class="ap__row">
              <span class="ap__num">{{ String(row.chapter).padStart(3, '0') }}</span>
              <div class="ap__rowmain">
                <div class="ap__rowtop">
                  <strong>{{ row.title || `第 ${row.chapter} 章` }}</strong>
                  <Tag :tone="rowTone(row.status)" size="sm">{{ rowLabel(row.status) }}</Tag>
                  <span v-if="row.repairs > 0" class="ap__pill">自愈 {{ row.repairs }} 轮</span>
                  <span v-if="row.chars > 0" class="ap__pill">{{ row.chars.toLocaleString() }} 字</span>
                </div>
                <div class="ap__rowsub">{{ row.stage }}</div>
                <div v-if="row.reasons?.length" class="ap__reasons">
                  <Tag v-for="r in row.reasons" :key="r.code" tone="warn" size="sm">{{ r.label }}：{{ r.detail }}</Tag>
                </div>
                <div v-if="row.error" class="ap__rowerr">{{ row.error }}</div>
              </div>
              <Button size="sm" variant="ghost" @click="openChapter(row.chapter)">查看</Button>
            </div>
          </div>
        </Card>
      </div>

      <!-- 右栏：待你拍板 + L3 远端召回预演 -->
      <aside class="ns-stack">
        <Card
          eyebrow="Human Gate"
          title="待你拍板"
          :desc="humanQueue.length ? `共 ${humanQueue.length} 章需要你确认` : '普通章已自动存档'"
        >
          <EmptyState
            v-if="!humanQueue.length"
            title="当前没有需要拍板的章节"
            description="只有卷末、核心伏笔回收、核心人物生死或自愈仍卡住的章会出现在这里。"
          />
          <div v-else class="ap__queue">
            <div v-for="item in humanQueue" :key="item.chapter" class="ap__qitem">
              <div class="ap__rowtop">
                <span class="ap__num">{{ String(item.chapter).padStart(3, '0') }}</span>
                <strong>{{ item.title }}</strong>
                <Tag :tone="item.mode === 'human_gate' ? 'warn' : 'neutral'" size="sm">
                  {{ item.mode === 'human_gate' ? '关键节点' : '待确认' }}
                </Tag>
              </div>
              <div v-if="item.reasons.length" class="ap__reasons">
                <span v-for="r in item.reasons" :key="r.code" class="ap__reason">
                  <b>{{ r.label }}</b>：{{ r.detail }}
                </span>
              </div>
              <div class="ap__qactions">
                <Button size="sm" variant="pink" @click="openChapter(item.chapter)">去审阅</Button>
                <Button size="sm" variant="ghost" @click="approveNow(item.chapter)">直接放行</Button>
              </div>
            </div>
          </div>
        </Card>

        <Card
          eyebrow="L3 Recall"
          title="远端记忆与写前预检"
          desc="第 89 章以前的细节按实体与关键词自动召回"
        >
          <div v-if="precheck" class="ap__precheck">
            <div class="ap__subhead">
              <span>第 {{ precheck.chapter }} 章细纲预检</span>
              <Tag :tone="precheck.conflicts.some((c) => c.severity === 'high') ? 'warn' : 'ok'" size="sm">
                {{ precheck.conflicts.length ? `${precheck.conflicts.length} 条提醒` : '无冲突' }}
              </Tag>
            </div>
            <ul v-if="precheck.conflicts.length" class="ap__clist">
              <li v-for="(c, i) in precheck.conflicts" :key="i">{{ c.message }}</li>
            </ul>
          </div>

          <div class="ap__recall">
            <div class="ap__subhead">
              <span>L3 召回预演</span>
              <div class="ap__recallbar">
                <input v-model.number="recallChapter" type="number" min="1" :max="targetChapters" />
                <Button size="sm" variant="ghost" @click="onPreviewRecall">预演</Button>
              </div>
            </div>
            <p v-if="!recall || !recall.items.length" class="ap__muted">
              写第 {{ recallChapter }} 章时近 {{ recall?.window ?? 88 }} 章已覆盖所有相关记忆。
            </p>
            <div v-else class="ap__ritems">
              <div v-for="hit in recall.items" :key="hit.chapter" class="ap__ritem">
                <div class="ap__rowtop">
                  <strong>第 {{ hit.chapter }} 章《{{ hit.title }}》</strong>
                  <span class="ap__pill">分 {{ hit.score }}</span>
                  <Button size="sm" variant="ghost" @click="onTogglePin(hit.chapter, hit.pinned ? null : true)">
                    {{ hit.pinned ? '取消固定' : '固定' }}
                  </Button>
                  <Button size="sm" variant="ghost" @click="onTogglePin(hit.chapter, false)">排除</Button>
                </div>
                <div class="ap__why">{{ hit.why.join(' · ') }}</div>
                <p class="ap__excerpt">{{ hit.excerpt }}</p>
              </div>
            </div>
          </div>

          <template #footer>
            <Button size="sm" variant="ghost" :disabled="indexBusy" @click="onRebuildIndex">
              {{ indexBusy ? '重建中…' : '重建 L3 索引 →' }}
            </Button>
          </template>
        </Card>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.ap {
  padding-top: 24px;
}
.ap__err {
  margin: 0 0 16px;
  padding: 10px 14px;
  border-radius: var(--ns-r-md);
  background: var(--ns-bad-soft);
  color: var(--ns-bad);
  font-size: var(--ns-fs-12);
}

/* ---- hero：对齐 OverviewView ---- */
.ap-hero {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(300px, 1fr);
  gap: 20px;
  padding: 20px 22px;
  margin-bottom: 16px;
  border: 1px solid var(--ns-line);
  border-radius: var(--ns-r-lg);
  background:
    radial-gradient(120% 160% at 100% 0%, var(--ns-pink-soft) 0%, transparent 52%),
    var(--ns-card);
  box-shadow: var(--ns-shadow-1);
}
@media (max-width: 980px) {
  .ap-hero {
    grid-template-columns: 1fr;
  }
}
.ap-hero__meta {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  color: var(--ns-ink-3);
}
.ap-hero__badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
  color: var(--ns-pink);
}
.ap-hero__badge::before {
  content: '';
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--ns-pink);
  box-shadow: 0 0 0 0 var(--ns-pink-line);
  animation: ap-pulse 2.2s infinite;
}
@keyframes ap-pulse {
  0% { box-shadow: 0 0 0 0 var(--ns-pink-line); }
  70% { box-shadow: 0 0 0 7px transparent; }
  100% { box-shadow: 0 0 0 0 transparent; }
}
.ap-hero__dot {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: var(--ns-ink-4);
}
.ap-hero__title {
  margin: 8px 0 6px;
  font-size: var(--ns-fs-22);
  line-height: var(--ns-lh-tight);
  color: var(--ns-ink);
}
.ap-hero__desc {
  margin: 0 0 14px;
  font-size: var(--ns-fs-12);
  color: var(--ns-ink-2);
  line-height: 1.6;
}
.ap-hero__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.ap-hero__side {
  display: grid;
  gap: 12px;
  align-content: center;
  padding: 14px 16px;
  border: 1px solid var(--ns-line);
  border-radius: var(--ns-r-md);
  background: var(--ns-card-2);
}
.ap-range {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
}
.ap-field {
  display: grid;
  gap: 4px;
  font-size: var(--ns-fs-11);
  color: var(--ns-ink-3);
}
.ap-field input,
.ap__recallbar input {
  width: 100%;
  padding: 6px 10px;
  border: 1px solid var(--ns-line-2);
  border-radius: var(--ns-r-sm);
  background: var(--ns-card);
  color: var(--ns-ink);
  font-size: var(--ns-fs-12);
  font-variant-numeric: tabular-nums;
}
.ap-checks {
  display: grid;
  gap: 6px;
}
.ap-check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--ns-fs-12);
  color: var(--ns-ink-2);
  cursor: pointer;
}
.ap__stats {
  margin-bottom: 16px;
}

/* ---- 6 阶段动态流水线轨道 ---- */
.ap-track {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 6px;
  padding: 10px 12px;
  margin-bottom: 14px;
  border: 1px solid var(--ns-line);
  border-radius: var(--ns-r-md);
  background: var(--ns-card-2);
}
@media (max-width: 720px) {
  .ap-track {
    grid-template-columns: repeat(3, 1fr);
  }
}
.ap-track__step {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--ns-fs-11);
  color: var(--ns-ink-4);
  transition: color 0.2s ease;
}
.ap-track__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--ns-line-2);
  flex: none;
  transition: background 0.2s ease, box-shadow 0.2s ease;
}
.ap-track__step--done {
  color: var(--ns-ok);
}
.ap-track__step--done .ap-track__dot {
  background: var(--ns-ok);
}
.ap-track__step--active {
  color: var(--ns-pink);
  font-weight: 600;
}
.ap-track__step--active .ap-track__dot {
  background: var(--ns-pink);
  animation: ap-pulse 1.6s infinite;
}

/* ---- 列表与卡片内容 ---- */
.ap__note {
  margin: 0 0 10px;
  font-size: var(--ns-fs-12);
  color: var(--ns-ink-2);
}
.ap__list,
.ap__queue,
.ap__ritems {
  display: grid;
  gap: 10px;
}
.ap__row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--ns-line);
  border-radius: var(--ns-r-md);
  background: var(--ns-card-2);
}
.ap__num {
  font-family: var(--ns-mono);
  font-size: var(--ns-fs-12);
  color: var(--ns-ink-3);
  padding-top: 2px;
}
.ap__rowmain {
  flex: 1;
  min-width: 0;
  display: grid;
  gap: 4px;
}
.ap__rowtop {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: var(--ns-fs-13);
}
.ap__rowsub {
  font-size: var(--ns-fs-12);
  color: var(--ns-ink-2);
}
.ap__rowerr {
  font-size: var(--ns-fs-12);
  color: var(--ns-bad);
}
.ap__pill {
  font-size: var(--ns-fs-11);
  color: var(--ns-ink-3);
  font-variant-numeric: tabular-nums;
}
.ap__reasons {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.ap__reason {
  font-size: var(--ns-fs-12);
  color: var(--ns-ink-2);
}
.ap__qitem {
  display: grid;
  gap: 8px;
  padding: 12px;
  border: 1px solid var(--ns-line);
  border-radius: var(--ns-r-md);
  background: var(--ns-card-2);
}
.ap__qactions {
  display: flex;
  gap: 8px;
}
.ap__precheck,
.ap__recall {
  display: grid;
  gap: 8px;
}
.ap__recall {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--ns-line);
}
.ap__subhead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--ns-fs-12);
  font-weight: 600;
  color: var(--ns-ink);
}
.ap__recallbar {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 140px;
}
.ap__clist {
  margin: 0;
  padding-left: 18px;
  font-size: var(--ns-fs-12);
  color: var(--ns-ink-2);
}
.ap__muted {
  margin: 0;
  font-size: var(--ns-fs-12);
  color: var(--ns-ink-3);
  line-height: 1.6;
}
.ap__ritem {
  padding: 10px;
  border: 1px solid var(--ns-line);
  border-radius: var(--ns-r-md);
  background: var(--ns-card-2);
  display: grid;
  gap: 4px;
}
.ap__why {
  font-size: var(--ns-fs-11);
  color: var(--ns-pink);
}
.ap__excerpt {
  margin: 0;
  font-size: var(--ns-fs-12);
  color: var(--ns-ink-2);
  line-height: 1.55;
}
</style>
