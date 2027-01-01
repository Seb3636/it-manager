// Drei Stufen: Handy (Tabs unten), rail = Leiste links (Tablet hochkant, Handy quer), split = zusätzlich Liste und Detail nebeneinander
import { reactive } from 'vue'

export const layout = reactive({ rail: false, split: false })
for (const [key, query] of [['rail', '(min-width: 600px)'], ['split', '(min-width: 900px) and (min-height: 480px)']]) {
  const m = matchMedia(query)
  layout[key] = m.matches
  m.addEventListener('change', () => { layout[key] = m.matches })
}
