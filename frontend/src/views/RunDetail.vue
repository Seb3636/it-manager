<script setup>
import RunView from '../components/RunView.vue'
defineProps({ id: String })
</script>

<template>
  <div class="page-head"><router-link to="/runs" class="muted">Ausführungen /</router-link><h1>#{{ id }}</h1></div>
  <RunView :run-id="id" />
</template>
