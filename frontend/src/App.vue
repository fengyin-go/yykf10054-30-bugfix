<template>
  <div class="app-shell">
    <aside class="app-side">
      <h1 class="app-title">故障诊断台</h1>
      <nav class="nav-list">
        <RouterLink v-for="item in navItems" :key="item.path" :to="item.path" class="nav-item">
          {{ item.label }}
        </RouterLink>
      </nav>
    </aside>
    <main class="app-main">
      <header class="app-head">
        <span class="head-desc">本地分类模型根据设备运行参数和历史检修记录判断故障类型，展示判断依据并将低置信度预测交给人工研判。</span>
      </header>
      <RouterView :key="$route.path" />
    </main>
  </div>
</template>

<script setup lang="ts">
const navItems = [{ label: "运营概览", path: "/" }, { label: "诊断分析台", path: "/diagnosis-lab" }, { label: "设备台账", path: "/device" }, { label: "运行参数", path: "/parameter" }, { label: "诊断模型", path: "/model" }, { label: "诊断预测", path: "/prediction" }, { label: "人工研判", path: "/review" }, { label: "维修记录", path: "/repair_log" }, { label: "传感器校准", path: "/sensor" }, { label: "趋势分析", path: "/trend" }, { label: "振动监测", path: "/vibration" }, { label: "温度热像", path: "/thermal" }, { label: "润滑油分析", path: "/lubrication" }, { label: "部件关联", path: "/component" }, { label: "训练样本", path: "/training" }, { label: "纠错记录", path: "/feedback" }, { label: "停机记录", path: "/downtime" }, { label: "诊断规则", path: "/rule" }, { label: "告警策略", path: "/alarm" }, { label: "检修计划", path: "/plan" }, { label: "可靠性指标", path: "/mtbf" }, { label: "诊断审计", path: "/audit" }]
</script>
