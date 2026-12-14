<script setup lang="ts">
import SpreadPilotRecords from '@/components/records/SpreadPilotRecords.vue'
</script>

<template>
  <section class="page">
    <header class="page-head">
      <div>
        <p class="overline"><b>03</b>二号工位</p>
        <h1 class="page-title">全场让分试点</h1>
        <p class="page-sub">按日固定赛程、赛前锁定与赛后结算的试点台账，只用于对照方法误差。</p>
      </div>
      <div class="page-actions"><RouterLink class="btn" to="/records">返回注单记录</RouterLink></div>
    </header>
    <SpreadPilotRecords />
  </section>
</template>
