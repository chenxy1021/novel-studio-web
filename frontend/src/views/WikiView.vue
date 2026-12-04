<script setup lang="ts">
import { computed, ref } from 'vue'
import { EmptyState, Tag } from '@/design'
import PageHeader from '@/components/PageHeader.vue'
import { useStudio } from '@/stores/studio'

type WikiTab = 'all' | 'characters' | 'items' | 'locations' | 'factions' | 'rules' | 'foreshadows'

const studio = useStudio()
const activeTab = ref<WikiTab>('all')
const query = ref('')

const tabs: Array<{ key: WikiTab; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'characters', label: '人物' },
  { key: 'items', label: '物品' },
  { key: 'locations', label: '地点' },
  { key: 'factions', label: '势力' },
  { key: 'rules', label: '规则' },
  { key: 'foreshadows', label: '伏笔' },
]

const q = computed(() => query.value.trim().toLowerCase())

function matchText(...parts: unknown[]): boolean {
  if (!q.value) return true
  return parts.some((p) => String(p ?? '').toLowerCase().includes(q.value))
}

const characters = computed(() =>
  (studio.characters ?? []).filter((c: any) =>
    matchText(c.name, c.role, c.personality, c.location, c.status, c.aliases?.join(' ')),
  ),
)
const items = computed(() =>
  (studio.items ?? []).filter((it: any) =>
    matchText(it.name, it.type, it.holder, it.state, it.function),
  ),
)
const locations = computed(() =>
  (studio.locations ?? []).filter((l: any) =>
    matchText(l.name, l.text, l.accessRules),
  ),
)
const factions = computed(() =>
  (studio.factions ?? []).filter((f: any) =>
    matchText(f.name, f.text, f.leader, f.representatives),
  ),
)
const rules = computed(() =>
  (studio.rules ?? []).filter((r: any) =>
    matchText(r.name, r.text, r.enforce, r.cost),
  ),
)
const foreshadows = computed(() =>
  (studio.foreshadows ?? []).filter((f) =>
    matchText(f.name, f.plantBeat, f.revealChange, f.status),
  ),
)

const totalCount = computed(
  () =>
    characters.value.length +
    items.value.length +
    locations.value.length +
    factions.value.length +
    rules.value.length +
    foreshadows.value.length,
)

function statusTone(s: unknown) {
  const v = String(s || '')
  if (v === 'dead' || v === '死亡') return 'warn'
  if (v === 'missing' || v === '失踪' || v === 'exited' || v === '退场') return 'neutral'
  return 'ok'
}

function statusLabel(s: unknown) {
  const map: Record<string, string> = {
    active: '在场',
    dead: '已死亡',
    missing: '失踪',
    exited: '已退场',
  }
  return map[String(s || '')] || String(s || '在场')
}

function show(tab: WikiTab) {
  return activeTab.value === 'all' || activeTab.value === tab
}
</script>

<template>
  <div class="wiki ns-page">
    <PageHeader
      eyebrow="Live Wiki · 实时世界百科"
      title="动态百科全书"
      desc="由全书账本与记忆回写自动维护的只读百科。写到第 1000 章也能随时秒查人物生死、物品归属、地点与伏笔状态。"
    >
      <Tag tone="info" dot>共 {{ totalCount }} 条词条</Tag>
    </PageHeader>

    <div class="wiki__bar">
      <div class="wiki__tabs" role="tablist">
        <button
          v-for="t in tabs"
          :key="t.key"
          type="button"
          class="wiki__tab"
          :class="{ 'wiki__tab--on': activeTab === t.key }"
          @click="activeTab = t.key"
        >
          {{ t.label }}
        </button>
      </div>
      <input
        v-model="query"
        type="search"
        class="wiki__search"
        placeholder="搜索人物、法宝、地点、势力、规则或伏笔…"
      />
    </div>

    <EmptyState
      v-if="totalCount === 0"
      title="没有匹配的百科词条"
      description="换个关键词试试，或先在「开书」流程生成世界观与设定。"
    />

    <div v-else class="wiki__sections">
      <section v-if="show('characters') && characters.length" class="wiki__sec">
        <h2 class="wiki__heading">人物档案 <span>{{ characters.length }}</span></h2>
        <div class="wiki__grid">
          <article v-for="(c, i) in characters" :key="String(c.name) + i" class="wiki__card">
            <div class="wiki__cardhead">
              <strong>{{ c.name }}</strong>
              <Tag :tone="statusTone(c.status)" size="sm">{{ statusLabel(c.status) }}</Tag>
              <Tag v-if="c.importance" tone="pink" size="sm">{{ c.importance }}</Tag>
            </div>
            <p v-if="c.role || c.personality" class="wiki__meta">{{ [c.role, c.personality].filter(Boolean).join(' · ') }}</p>
            <div class="wiki__kv">
              <span v-if="c.location"><b>当前位置</b>：{{ c.location }}<template v-if="c.locationAt">（第{{ c.locationAt }}章）</template></span>
              <span v-if="c.firstChapter"><b>首次登场</b>：第 {{ c.firstChapter }} 章</span>
              <span v-if="c.want"><b>目标</b>：{{ c.want }}</span>
            </div>
          </article>
        </div>
      </section>

      <section v-if="show('items') && items.length" class="wiki__sec">
        <h2 class="wiki__heading">关键物品 <span>{{ items.length }}</span></h2>
        <div class="wiki__grid">
          <article v-for="(it, i) in items" :key="String(it.name) + i" class="wiki__card">
            <div class="wiki__cardhead">
              <strong>{{ it.name }}</strong>
              <Tag v-if="it.state" size="sm">{{ it.state }}</Tag>
            </div>
            <p v-if="it.function" class="wiki__meta">{{ it.function }}</p>
            <div class="wiki__kv">
              <span v-if="it.holder"><b>当前持有</b>：{{ it.holder }}<template v-if="it.holderAt">（截至第{{ it.holderAt }}章）</template></span>
              <span v-if="it.type"><b>类型</b>：{{ it.type }}</span>
            </div>
          </article>
        </div>
      </section>

      <section v-if="show('locations') && locations.length" class="wiki__sec">
        <h2 class="wiki__heading">地点风貌 <span>{{ locations.length }}</span></h2>
        <div class="wiki__grid">
          <article v-for="(loc, i) in locations" :key="String(loc.name) + i" class="wiki__card">
            <div class="wiki__cardhead"><strong>{{ loc.name }}</strong></div>
            <p v-if="loc.text" class="wiki__meta">{{ loc.text }}</p>
            <div v-if="loc.accessRules" class="wiki__kv"><span><b>进入规则</b>：{{ loc.accessRules }}</span></div>
          </article>
        </div>
      </section>

      <section v-if="show('factions') && factions.length" class="wiki__sec">
        <h2 class="wiki__heading">势力阵营 <span>{{ factions.length }}</span></h2>
        <div class="wiki__grid">
          <article v-for="(f, i) in factions" :key="String(f.name) + i" class="wiki__card">
            <div class="wiki__cardhead">
              <strong>{{ f.name }}</strong>
              <Tag v-if="f.leader" size="sm">首领：{{ f.leader }}</Tag>
            </div>
            <p v-if="f.nature" class="wiki__meta">{{ f.nature }}</p>
          </article>
        </div>
      </section>

      <section v-if="show('rules') && rules.length" class="wiki__sec">
        <h2 class="wiki__heading">世界规则 <span>{{ rules.length }}</span></h2>
        <div class="wiki__grid">
          <article v-for="(r, i) in rules" :key="String(r.name) + i" class="wiki__card">
            <div class="wiki__cardhead">
              <strong>{{ r.name }}</strong>
              <Tag tone="info" size="sm">{{ r.enforce || '铁律' }}</Tag>
            </div>
            <p v-if="r.text" class="wiki__meta">{{ r.text }}</p>
            <div v-if="r.cost" class="wiki__kv"><span><b>代价</b>：{{ r.cost }}</span></div>
          </article>
        </div>
      </section>

      <section v-if="show('foreshadows') && foreshadows.length" class="wiki__sec">
        <h2 class="wiki__heading">伏笔账本 <span>{{ foreshadows.length }}</span></h2>
        <div class="wiki__grid">
          <article v-for="fs in foreshadows" :key="fs.id" class="wiki__card">
            <div class="wiki__cardhead">
              <strong>{{ fs.name }}</strong>
              <Tag :tone="fs.status === 'paid' ? 'ok' : fs.overdue ? 'warn' : 'neutral'" size="sm">
                {{ fs.status === 'paid' ? '已回收' : fs.overdue ? '已到期' : '未收' }}
              </Tag>
            </div>
            <p v-if="fs.plantBeat" class="wiki__meta">{{ fs.plantBeat }}</p>
            <div class="wiki__kv">
              <span><b>埋设</b>：第 {{ fs.plantedChapter }} 章 → <b>计划回收</b>：第 {{ fs.dueChapter || '?' }} 章</span>
            </div>
          </article>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.wiki {
  padding-top: 24px;
}
.wiki__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 20px;
}
.wiki__tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.wiki__tab {
  appearance: none;
  border: 1px solid var(--ns-line);
  background: var(--ns-card);
  color: var(--ns-ink-2);
  padding: 6px 12px;
  border-radius: var(--ns-r-pill);
  font-size: var(--ns-fs-12);
  font-weight: 500;
  cursor: pointer;
  transition: all 0.16s ease;
}
.wiki__tab:hover {
  border-color: var(--ns-line-2);
  color: var(--ns-ink);
}
.wiki__tab--on {
  background: var(--ns-pink);
  border-color: var(--ns-pink);
  color: #fff;
}
.wiki__search {
  width: 280px;
  max-width: 100%;
  padding: 7px 12px;
  border: 1px solid var(--ns-line-2);
  border-radius: var(--ns-r-sm);
  background: var(--ns-card);
  color: var(--ns-ink);
  font-size: var(--ns-fs-12);
}
.wiki__sections {
  display: grid;
  gap: 24px;
}
.wiki__heading {
  margin: 0 0 12px;
  font-size: var(--ns-fs-14);
  font-weight: 600;
  color: var(--ns-ink);
  display: flex;
  align-items: center;
  gap: 8px;
}
.wiki__heading span {
  font-size: var(--ns-fs-11);
  color: var(--ns-ink-3);
  font-weight: 500;
}
.wiki__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 12px;
}
.wiki__card {
  padding: 14px 16px;
  border: 1px solid var(--ns-line);
  border-radius: var(--ns-r-lg);
  background: color-mix(in srgb, var(--ns-card) 85%, transparent);
  backdrop-filter: blur(10px);
  box-shadow: var(--ns-shadow-1);
  display: grid;
  gap: 8px;
  animation: ns-wiki-in 0.32s cubic-bezier(0.16, 1, 0.3, 1) both;
  transition: transform 0.2s ease, border-color 0.2s ease, box-shadow 0.2s ease;
}
@keyframes ns-wiki-in {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: none; }
}
.wiki__card:hover {
  transform: translateY(-2px);
  border-color: var(--ns-pink-line);
  box-shadow: var(--ns-shadow-2);
}
.wiki__cardhead {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: var(--ns-fs-14);
}
.wiki__meta {
  margin: 0;
  font-size: var(--ns-fs-12);
  color: var(--ns-ink-2);
  line-height: 1.55;
}
.wiki__kv {
  display: grid;
  gap: 3px;
  font-size: var(--ns-fs-11);
  color: var(--ns-ink-3);
}
.wiki__kv b {
  color: var(--ns-ink-2);
  font-weight: 600;
}
</style>
