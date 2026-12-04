<script setup lang="ts">
withDefaults(defineProps<{ label: string; value: string | number; unit?: string; note?: string; tone?: 'plain' | 'pink' | 'gold' }>(), {
  unit: '',
  note: '',
  tone: 'plain',
})
</script>

<template>
  <div class="stat" :class="`stat--${tone}`">
    <div class="stat__label">{{ label }}</div>
    <div class="stat__value ns-num">
      {{ value }}<small v-if="unit">{{ unit }}</small>
    </div>
    <div v-if="note" class="stat__note">{{ note }}</div>
  </div>
</template>

<style scoped>
.stat {
  display: grid;
  gap: 4px;
  padding: 14px 16px 15px;
  background: var(--ns-card);
  border: 1px solid var(--ns-line);
  border-radius: var(--ns-r-lg);
  box-shadow: var(--ns-shadow-1);
  min-width: 0;
  animation: ns-stat-in 0.38s cubic-bezier(0.16, 1, 0.3, 1) both;
  transition: transform 0.2s ease, box-shadow 0.2s ease, border-color 0.2s ease;
}
@keyframes ns-stat-in {
  from {
    opacity: 0;
    transform: translateY(12px) scale(0.985);
  }
  to {
    opacity: 1;
    transform: none;
  }
}
.stat:hover {
  transform: translateY(-3px);
  box-shadow: var(--ns-shadow-2);
  border-color: var(--ns-pink-line);
}
.stat--pink {
  background: var(--ns-pink-soft);
  border-color: var(--ns-pink-line);
}
.stat--gold {
  background: var(--ns-gold-soft);
  border-color: color-mix(in srgb, var(--ns-gold) 22%, transparent);
}
.stat__label {
  font-size: var(--ns-fs-11);
  color: var(--ns-ink-3);
  font-weight: 600;
  letter-spacing: 0.02em;
}
.stat__value {
  font-family: var(--ns-sans);
  font-size: var(--ns-fs-28);
  font-weight: 700;
  line-height: 1.15;
  letter-spacing: -0.025em;
  color: var(--ns-ink);
}
.stat__value small {
  font-family: var(--ns-sans);
  font-size: var(--ns-fs-12);
  font-weight: 500;
  color: var(--ns-ink-3);
  margin-left: 3px;
}
.stat__note {
  font-size: 11.5px;
  color: var(--ns-ink-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
