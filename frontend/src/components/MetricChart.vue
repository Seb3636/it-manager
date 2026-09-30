<script setup>
import { Chart, LineController, LineElement, PointElement, LinearScale, CategoryScale, Filler, Tooltip, Legend } from 'chart.js'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

Chart.register(LineController, LineElement, PointElement, LinearScale, CategoryScale, Filler, Tooltip, Legend)

const props = defineProps({
  data: Array, series: Array, // [{ key, label, color }]
  max: Number, format: { type: Function, default: v => v },
})
const canvas = ref()
let chart

function build() {
  const css = getComputedStyle(document.documentElement)
  const grid = css.getPropertyValue('--border').trim()
  const muted = css.getPropertyValue('--muted').trim()
  const labels = props.data.map(d => new Date(d.ts).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' }))
  const cfg = {
    type: 'line',
    data: {
      labels,
      datasets: props.series.map(s => ({
        label: s.label, data: props.data.map(d => d[s.key]), borderColor: s.color,
        backgroundColor: s.color + '22', fill: props.series.length === 1, tension: .25, pointRadius: 0, borderWidth: 1.5,
      })),
    },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: props.series.length > 1, labels: { color: muted, boxWidth: 10 } },
        tooltip: { callbacks: { label: c => `${c.dataset.label}: ${props.format(c.parsed.y)}` } },
      },
      scales: {
        x: { ticks: { color: muted, maxTicksLimit: 8, maxRotation: 0 }, grid: { color: grid } },
        y: { min: 0, max: props.max, ticks: { color: muted, callback: v => props.format(v) }, grid: { color: grid } },
      },
    },
  }
  chart?.destroy()
  chart = new Chart(canvas.value, cfg)
}

onMounted(build)
watch(() => props.data, build)
onBeforeUnmount(() => chart?.destroy())
</script>

<template>
  <div class="chart-box"><canvas ref="canvas"></canvas></div>
</template>
