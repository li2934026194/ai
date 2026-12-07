<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import { m7Api } from "@/api/m7";
import { useM7WorkspaceStore } from "@/stores/m7Workspace";
import { useM7MediaStore } from "@/stores/m7Media";
const ws = useM7WorkspaceStore();
const media = useM7MediaStore();
const tasks = ref<Array<{ job_id: string; status: string; progress: number; job_type: string; error_detail?: string }>>([]);
const error = ref("");
const pending = ref(false);
async function load() {
  try { tasks.value = (await m7Api.listJobs(ws.currentSku)).items.filter((t) => t.job_type.startsWith("COMFY_")); }
  catch (e) { error.value = (e as Error).message; }
}
async function resume(id: string) {
  pending.value = true;
  error.value = "";
  try { await media.waitForJob(id); await ws.hydrateSummary(); media.syncFromSummary(); }
  catch (e) { error.value = (e as Error).message; }
  finally { pending.value = false; await load(); }
}
onMounted(load);
watch(() => ws.currentSku, () => { media.stopPolling(); void load(); });
</script>
<template>
  <section class="card">
    <div class="card-title">已保存的真实生成任务 <button class="btn btn-sm" @click="load">刷新任务</button></div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="!tasks.length">暂无 ComfyUI 任务。任务提交后会保留，刷新页面也可继续同步。</p>
    <div v-for="task in tasks" :key="task.job_id" style="margin-bottom:8px">
      {{ task.job_id }} · {{ task.status }} · {{ task.progress }}%
      <span v-if="task.error_detail">{{ task.error_detail }}</span>
      <button v-if="['RUNNING', 'QUEUED'].includes(task.status)" class="btn btn-sm" :disabled="pending" @click="resume(task.job_id)">继续同步</button>
    </div>
    <p style="font-size:12px">生成成功仍需人工复核；此页面不自动发布到电商平台。</p>
  </section>
</template>
