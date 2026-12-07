<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import type { CopyAssetDTO } from "@/api/m7";
import { usePermission } from "@/composables/usePermission";
import { m7Api } from "@/api/m7";
import {
  CORE_COPY_SLOT_DEFS,
  EXT_COPY_SLOT_DEFS,
  useM7CopyStore,
} from "@/stores/m7Copy";
import { useM7WorkspaceStore } from "@/stores/m7Workspace";

const ws = useM7WorkspaceStore();
const copy = useM7CopyStore();
const { canEdit } = usePermission();
const router = useRouter();
const translations = ref<Record<string, string>>({});
const translationErrors = ref<Record<string, string>>({});
const translationPending = ref<Record<string, boolean>>({});
const adoptionDecision = ref<Record<string, "ask" | "done">>({});
const editDialog = ref<{ slot: string; text: string } | null>(null);
const hasChinese = (value: string) => /[\u3400-\u9fff]/.test(value);
function adoptBlockReason(variant: CopyAssetDTO): string {
  const text = variant.content_json?.text || "";
  if (hasChinese(text)) return "含中文，不能作为英文 Listing 采纳";
  const scan = variant.scan_result_json;
  if (!scan) return "未通过合规扫描，请换一条或重新生成";
  if (scan.passed) return "";
  if (scan.over_len) {
    const current = scan.limit_unit === "bytes" ? `${scan.utf8_bytes} 字节` : `${scan.char_count} 字符`;
    const unit = scan.limit_unit === "bytes" ? "字节" : "字符";
    return `超出长度上限：当前 ${current} > ${scan.max_limit} ${unit}`;
  }
  if (scan.ban_hits?.length) return `命中禁用词：${scan.ban_hits.join("、")}`;
  if (scan.trademark_hits?.length) return `命中商标词：${scan.trademark_hits.join("、")}`;
  if (scan.regulatory_hits?.length) return `命中监管词：${scan.regulatory_hits.join("、")}`;
  return "未通过合规扫描，请换一条或重新生成";
}
const selectedFor = (slot: string) => ws.summary?.selected_copy_assets?.[slot];
const translationKey = (asset: Partial<CopyAssetDTO>) => `${asset.asset_id}:${asset.version}`;
async function ensureTranslation(asset: Partial<CopyAssetDTO>) {
  if (!asset.asset_id || !asset.version || hasChinese(asset.content_json?.text || "")) return;
  const key = translationKey(asset);
  if (translations.value[key] || translationPending.value[key]) return;
  const cached = localStorage.getItem(`m7-translation:${key}`);
  if (cached) { translations.value[key] = cached; return; }
  translationPending.value[key] = true;
  try {
    const result = await m7Api.translateCopyPreview(asset.asset_id);
    if (result.version === asset.version) {
      translations.value[key] = result.translation_zh;
      localStorage.setItem(`m7-translation:${key}`, result.translation_zh);
      translationErrors.value[key] = "";
    }
  } catch (error) { translationErrors.value[key] = (error as Error).message; }
  finally { translationPending.value[key] = false; }
}
function loadSelectedTranslations() {
  for (const slot of CORE_COPY_SLOT_DEFS) {
    const asset = selectedFor(slot.key);
    if (asset?.asset_id) void ensureTranslation(asset);
  }
}
async function adopt(slot: string, asset: CopyAssetDTO) {
  copy.activateSlot(slot);
  if (await copy.selectVariant(asset)) {
    adoptionDecision.value[slot] = "ask";
    const selected = selectedFor(slot);
    if (selected && CORE_COPY_SLOT_DEFS.some((item) => item.key === slot)) void ensureTranslation(selected);
  }
}
function openEdit(slot: string) {
  const selected = selectedFor(slot);
  if (!selected?.asset_id) return;
  copy.activateSlot(slot);
  editDialog.value = { slot, text: selected.content_json?.text || "" };
}
async function submitEdit() {
  const dialog = editDialog.value;
  if (!dialog) return;
  copy.activateSlot(dialog.slot);
  copy.editingText = dialog.text;
  if (await copy.saveManualEdit()) {
    adoptionDecision.value[dialog.slot] = "done";
    editDialog.value = null;
    const selected = selectedFor(dialog.slot);
    if (selected && CORE_COPY_SLOT_DEFS.some((item) => item.key === dialog.slot)) void ensureTranslation(selected);
  }
}

const previewImage = computed(() => ws.summary?.buyer_preview.product_reference?.media_url || ws.summary?.buyer_preview.images?.[0]?.media_url || "");

const coreDoneCount = computed(
  () => CORE_COPY_SLOT_DEFS.filter((slot) => {
    const selected = selectedFor(slot.key);
    return Boolean(selected?.asset_id && !hasChinese(selected.content_json?.text || ""));
  }).length
);
const extDoneCount = computed(
  () => EXT_COPY_SLOT_DEFS.filter((s) => Boolean(ws.summary?.selected_copy_assets?.[s.key])).length
);

function switchSlot(slotKey: string) {
  copy.activateSlot(slotKey);
}

watch(
  () => [ws.currentSku, ws.platform],
  () => { copy.variantsBySlot = {}; copy.variants = []; adoptionDecision.value = {}; editDialog.value = null; void copy.loadLatestCandidates(); },
);

watch(
  () => [ws.currentSku, ws.platform, ws.summary],
  () => {
    copy.loadSelectedFromSummary();
    loadSelectedTranslations();
  },
  { immediate: true }
);

onMounted(() => {
  copy.loadSelectedFromSummary();
});
</script>

<template>
  <div v-if="ws.currentProduct" class="alert alert-blue">
    资料来源：{{ ws.currentProduct.data_source === 'OPEN_PUBLIC' ? '真实公开商品页面（商家声明，非内部实测）' : ws.currentProduct.data_source || '待核实' }}
    <a v-if="ws.currentProduct.source_reference?.startsWith('https://')" :href="ws.currentProduct.source_reference" target="_blank" rel="noopener noreferrer">查看原始来源</a>
    <span v-if="!ws.currentProduct.generation_ready"> · 来源待核实，暂不可生成</span>
  </div>
  <div>
    <!-- 归纳 KPI 条 -->
    <div class="grid-4" style="margin-bottom:14px;">
      <div class="kpi-card">
        <div class="kpi-label">核心文案槽位</div>
        <div class="kpi-val" :style="{ color: coreDoneCount === 4 ? '#047857' : '#1d4ed8' }">{{ coreDoneCount }} / 4</div>
        <div class="kpi-sub">标题 · 五点 · 描述 · 搜索词</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">扩展文案槽位</div>
        <div class="kpi-val">{{ extDoneCount }} / 6</div>
        <div class="kpi-sub">独立统计不占核心进度</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">当前定价 / 类目</div>
        <div class="kpi-val">${{ ws.currentProduct?.sale_price_usd ?? "--" }}</div>
        <div class="kpi-sub">{{ ws.currentProduct?.category_label_zh || "-" }}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">当前槽位扫描状态</div>
        <div class="kpi-val" :style="{ color: copy.scanResult?.passed === false ? '#b91c1c' : '#047857' }">
          {{ copy.scanResult ? (copy.scanResult.passed ? "合规通过" : "命中拦截") : "待扫描" }}
        </div>
        <div class="kpi-sub">三层词库 + 长度门禁</div>
      </div>
    </div>

    <!-- 紧凑事实与痛点锚定条 -->
    <div v-if="ws.currentProduct" class="summary-bar" style="flex-wrap:wrap;justify-content:space-between;">
      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
        <span class="pill p-blue">M0 实标参数</span>
        <span
          v-for="(val, key) in ws.currentProduct.specs"
          :key="key"
          class="pill p-gray"
        >
          {{ key }}: {{ val || "待补" }}
        </span>
      </div>
      <div v-if="ws.currentProduct.faq?.pain_points?.length" style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
        <span class="pill p-amber">M1 买家痛点</span>
        <span style="font-size:12px;">{{ ws.currentProduct.faq.pain_points.join(" · ") }}</span>
      </div>
    </div>

    <div v-if="coreDoneCount === 4" class="summary-bar" style="justify-content:space-between;">
      <strong style="color:#047857;">核心文案 4/4 已采纳</strong>
      <button type="button" class="btn btn-primary" @click="router.push('/m7/images')">
        下一步：生成 1+4 套图 →
      </button>
    </div>

    <div v-if="previewImage" class="card"><img :src="previewImage" alt="商品参考图" style="width:120px;height:120px;object-fit:contain;" /></div>
    <div class="card">
      <div class="card-title">一次生成四类 Listing 英文文案</div>
      <p style="font-size:12px;color:#64748b;">生成核心标题、五点卖点、详情描述、后台搜索词各 3 个英文方案。会调用文案模型，可能产生少量费用；不会自动采纳。</p>
      <div class="grid-3" style="margin-bottom:10px;">
        <div><label class="field-label">输出语言</label><div class="input">English (en-US)</div></div>
        <div><label class="field-label">已核实必用词（可留空）</label><input v-model="copy.extraMust" class="input" :disabled="!canEdit" /></div>
        <div><label class="field-label">附加禁用词</label><input v-model="copy.extraBan" class="input" :disabled="!canEdit" /></div>
      </div>
      <button type="button" class="btn btn-primary btn-lg" :disabled="!canEdit || copy.busy || !ws.currentProduct?.generation_ready" @click="copy.generateAllCoreVariants()">{{ copy.busy ? "正在生成四类方案…" : "✨ 一次性生成四个板块各 3 个英文方案" }}</button>
      <span v-if="copy.generationProgress" style="margin-left:10px;">{{ copy.generationProgress }}</span>
      <div v-if="copy.errorMsg" class="alert alert-red" style="margin-top:10px;">{{ copy.errorMsg }}</div>
    </div>

    <section v-for="slot in CORE_COPY_SLOT_DEFS" :key="slot.key" class="card" style="margin-bottom:16px;">
      <div class="card-title">
        <span>{{ slot.label }}</span>
        <button type="button" class="btn btn-sm" :disabled="!canEdit || copy.busy || !ws.currentProduct?.generation_ready" @click="switchSlot(slot.key); copy.generateVariants()">单独重新生成 3 个英文方案</button>
        <button v-if="slot.key === 'copy_kw'" type="button" class="btn btn-sm btn-primary" :disabled="!canEdit || copy.busy || !ws.currentProduct?.generation_ready" @click="switchSlot(slot.key); copy.generateCompliantKeywords()">一键生成合规短词并采纳</button>
      </div>
      <div v-if="!copy.variantsForSlot(slot.key).length && !selectedFor(slot.key)" class="summary-bar">尚无候选方案。点击上方蓝色按钮可一次生成全部四类。</div>
      <div v-if="copy.variantsForSlot(slot.key).length" class="grid-3">
        <div v-for="variant in copy.variantsForSlot(slot.key).slice(0, 3)" :key="variant.asset_id" class="card" style="margin-bottom:8px;">
          <div class="card-title"><span>方案 {{ variant.variant_idx + 1 }}</span><span class="pill" :class="variant.scan_result_json?.passed ? 'p-green' : 'p-red'">{{ variant.scan_result_json?.passed ? "通过" : "待修正" }}</span></div>
          <p style="white-space:pre-wrap;line-height:1.6;">{{ variant.content_json.text }}</p>
          <p v-if="hasChinese(variant.content_json.text || '')" class="alert alert-red">此方案含中文，不能作为英文 Listing 采纳。</p>
          <p v-else-if="adoptBlockReason(variant)" class="alert alert-amber">无法采纳：{{ adoptBlockReason(variant) }}</p>
          <span v-if="selectedFor(slot.key)?.asset_id === variant.asset_id" class="pill p-green">已采纳</span>
          <button v-else type="button" class="btn btn-sm btn-primary" :disabled="!canEdit || copy.busy || !variant.scan_result_json?.passed || hasChinese(variant.content_json.text || '')" @click="adopt(slot.key, variant)">采纳此方案</button>
        </div>
      </div>
      <div v-if="selectedFor(slot.key)?.asset_id" class="card" style="border:1px solid #bbf7d0;margin-top:10px;">
        <div class="card-title"><span>{{ hasChinese(selectedFor(slot.key)?.content_json?.text || "") ? "旧文案待替换" : adoptionDecision[slot.key] === "ask" ? "已采纳 · 待确认" : "完成采纳" }}</span><span class="pill p-green">{{ slot.label }}</span></div>
        <div v-if="hasChinese(selectedFor(slot.key)?.content_json?.text || '')" class="alert alert-red">当前旧版文案含中文，不能用于 Amazon Listing。请重新生成纯英文方案并采纳。</div>
        <template v-else>
          <strong>English · Listing 原文</strong>
          <p style="white-space:pre-wrap;line-height:1.7;">{{ selectedFor(slot.key)?.content_json?.text }}</p>
          <strong>中文翻译 · 仅供学生查看</strong>
          <p v-if="translations[translationKey(selectedFor(slot.key) || {})]" style="white-space:pre-wrap;line-height:1.7;background:#f8fafc;padding:10px;">{{ translations[translationKey(selectedFor(slot.key) || {})] }}</p>
          <p v-else-if="translationPending[translationKey(selectedFor(slot.key) || {})]">正在获取完整中文翻译…</p>
          <div v-else class="alert alert-amber">中文翻译暂不可用：{{ translationErrors[translationKey(selectedFor(slot.key) || {})] || "请重试" }} <button class="btn btn-sm" @click="ensureTranslation(selectedFor(slot.key) || {})">重试翻译</button></div>
        </template>
        <div v-if="adoptionDecision[slot.key] === 'ask'" class="summary-bar" style="margin-top:12px;gap:8px;">
          <strong>是否需要局部修改？</strong>
          <button type="button" class="btn btn-sm" @click="openEdit(slot.key)">是，打开修改对话框</button>
          <button type="button" class="btn btn-sm btn-primary" @click="adoptionDecision[slot.key] = 'done'">否，完成采纳</button>
        </div>
        <button v-else type="button" class="btn btn-sm" :disabled="!canEdit" @click="openEdit(slot.key)">局部修改</button>
      </div>
    </section>

    <details class="card">
      <summary>扩展文案槽位</summary>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:10px;">
        <button v-for="slot in EXT_COPY_SLOT_DEFS" :key="slot.key" class="btn btn-sm" @click="switchSlot(slot.key)">{{ slot.label }}</button>
      </div>
      <template v-if="EXT_COPY_SLOT_DEFS.some((slot) => slot.key === copy.activeSlot)">
        <button class="btn btn-sm btn-primary" :disabled="!canEdit || copy.busy" @click="copy.generateVariants()">生成当前扩展槽位</button>
        <div v-for="variant in copy.variantsForSlot(copy.activeSlot)" :key="variant.asset_id" class="card">
          <p style="white-space:pre-wrap;">{{ variant.content_json.text }}</p>
          <button class="btn btn-sm" :disabled="!canEdit || copy.busy" @click="adopt(copy.activeSlot, variant)">采纳此方案</button>
        </div>
        <div v-if="selectedFor(copy.activeSlot)" class="card">
          <strong>已采纳扩展文案</strong><p style="white-space:pre-wrap;">{{ selectedFor(copy.activeSlot)?.content_json?.text }}</p>
          <button class="btn btn-sm" @click="openEdit(copy.activeSlot)">局部修改</button>
        </div>
      </template>
    </details>

    <div v-if="editDialog" class="m7-edit-overlay" @click.self="editDialog = null">
      <form class="card m7-edit-dialog" role="dialog" aria-modal="true" @submit.prevent="submitEdit()">
        <div class="card-title">局部修改 · {{ (CORE_COPY_SLOT_DEFS.find((slot) => slot.key === editDialog?.slot) || EXT_COPY_SLOT_DEFS.find((slot) => slot.key === editDialog?.slot))?.label }}</div>
        <p>请提交完整的英文修改稿；系统会重新扫描合规，原始版本保留。</p>
        <textarea v-model="editDialog.text" class="textarea" rows="10" :disabled="copy.busy" @input="copy.editingText = editDialog.text; copy.scheduleRealtimeScan()" />
        <p v-if="hasChinese(editDialog.text)" class="alert alert-red">Listing 修改稿必须全部使用英文。</p>
        <p v-if="copy.scanResult && !copy.scanResult.passed" class="alert alert-red">合规扫描未通过，请检查禁用词或长度。</p>
        <p v-if="copy.errorMsg" class="alert alert-red">{{ copy.errorMsg }}</p>
        <div style="display:flex;gap:8px;justify-content:flex-end;">
          <button type="button" class="btn" @click="editDialog = null">取消</button>
          <button type="submit" class="btn btn-primary" :disabled="copy.busy || !editDialog.text.trim() || hasChinese(editDialog.text)">提交修改并完成采纳</button>
        </div>
      </form>
    </div>
  </div>
</template>

<style scoped>
.m7-edit-overlay { position: fixed; inset: 0; z-index: 1000; background: rgba(15,23,42,.55); display: flex; align-items: center; justify-content: center; padding: 24px; }
.m7-edit-dialog { width: min(760px, 100%); max-height: 90vh; overflow: auto; background: white; }
</style>
