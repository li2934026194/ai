import { defineStore } from "pinia";
import { ref } from "vue";
import { M7ApiError } from "@/api/client";
import { m7Api, type CopyAssetDTO, type CopyScanResult } from "@/api/m7";
import { useM7WorkspaceStore } from "./m7Workspace";

export const CORE_COPY_SLOT_DEFS = [
  { key: "copy_title", label: "核心标题", core: true },
  { key: "copy_bullets", label: "五点卖点", core: true },
  { key: "copy_desc", label: "详情描述", core: true },
  { key: "copy_kw", label: "后台搜索词 (≤250B)", core: true },
] as const;

export const EXT_COPY_SLOT_DEFS = [
  { key: "copy_faq", label: "买家 FAQ 问答", core: false },
  { key: "copy_aplus_txt", label: "A+ 模块文案", core: false },
  { key: "copy_variant", label: "变体规格说明", core: false },
  { key: "copy_attr", label: "属性参数清单", core: false },
  { key: "copy_alt", label: "图片 Alt 无障碍描述", core: false },
  { key: "copy_warranty", label: "质保与售后说明", core: false },
] as const;

export const QUICK_MUST_CHIPS = ["CrossPilot Lab", "USB-C", "BPA-Free", "Lightweight"] as const;

export function escapeHtml(raw: string): string {
  return (raw || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function highlightCopyHtml(
  rawText: string,
  mustHits: string[] = [],
  badHits: string[] = []
): string {
  let out = escapeHtml(rawText);
  for (const term of badHits) {
    const t = term.trim();
    if (!t) continue;
    const re = new RegExp(`(${escapeRegExp(escapeHtml(t))})`, "gi");
    out = out.replace(
      re,
      '<mark style="background:#fee2e2;color:#991b1b;text-decoration:underline;padding:0 2px;border-radius:3px;">$1</mark>'
    );
  }
  for (const term of mustHits) {
    const t = term.trim();
    if (!t) continue;
    const re = new RegExp(`(${escapeRegExp(escapeHtml(t))})`, "gi");
    out = out.replace(
      re,
      '<mark style="background:#dcfce7;color:#166534;padding:0 2px;border-radius:3px;">$1</mark>'
    );
  }
  return out;
}

export const useM7CopyStore = defineStore("m7Copy", () => {
  const activeSlot = ref("copy_title");
  const lang = ref("en-US");
  const extraMust = ref("");
  const extraBan = ref("100% Best, Free Gift");

  const variants = ref<CopyAssetDTO[]>([]);
  const variantsBySlot = ref<Record<string, CopyAssetDTO[]>>({});
  function variantsForSlot(slot: string): CopyAssetDTO[] { return variantsBySlot.value[slot] || []; }
  function activateSlot(slot: string) { activeSlot.value = slot; variants.value = variantsForSlot(slot); loadSelectedFromSummary(); }
  const editingAssetId = ref("");
  const editingText = ref("");
  const origSnapshotText = ref("");
  const editingVersion = ref(1);
  const editStatus = ref<string>("AI_GENERATED");
  const scanResult = ref<CopyScanResult | null>(null);
  const errorMsg = ref("");
  const isConflict409 = ref(false);
  const busy = ref(false);
  const generationProgress = ref("");

  let scanTimer: ReturnType<typeof setTimeout> | null = null;

  function parseList(raw: string): string[] {
    return raw
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function appendMustChip(chip: string) {
    const cur = parseList(extraMust.value);
    if (!cur.some((x) => x.toLowerCase() === chip.toLowerCase())) {
      cur.push(chip);
      extraMust.value = cur.join(", ");
    }
    scheduleRealtimeScan();
  }

  function loadSelectedFromSummary() {
    const ws = useM7WorkspaceStore();
    const sel = ws.summary?.selected_copy_assets?.[activeSlot.value];
    if (sel && sel.asset_id) {
      editingAssetId.value = sel.asset_id;
      editingText.value = sel.content_json?.text || "";
      origSnapshotText.value = sel.orig_content_json?.text || sel.content_json?.text || "";
      editingVersion.value = sel.version || 1;
      editStatus.value = sel.edit_status || "AI_GENERATED";
      scanResult.value = sel.scan_result_json || null;
    } else {
      editingAssetId.value = "";
      editingText.value = "";
      origSnapshotText.value = "";
      editingVersion.value = 1;
      editStatus.value = "AI_GENERATED";
      scanResult.value = null;
    }
    errorMsg.value = "";
    isConflict409.value = false;
  }

  async function loadLatestCandidates() {
    const ws = useM7WorkspaceStore();
    const sku = ws.currentSku;
    const platform = ws.platform;
    if (!sku) return;
    try {
      const result = await m7Api.latestCopyCandidates(sku, platform);
      if (ws.currentSku !== sku || ws.platform !== platform) return;
      for (const [slot, items] of Object.entries(result.slots)) {
        if (!variantsBySlot.value[slot]?.length) variantsBySlot.value[slot] = items;
      }
      variants.value = variantsForSlot(activeSlot.value);
    } catch { /* 候选恢复失败不影响已采纳文案 */ }
  }

  async function createSlotVariants(slot: string, batchId: string, force = false): Promise<CopyAssetDTO[]> {
    const ws = useM7WorkspaceStore();
    generationProgress.value = `正在整理${CORE_COPY_SLOT_DEFS.find((item) => item.key === slot)?.label || slot}商品事实与草稿…`;
    const res = await m7Api.generateCopy({
      sku: ws.currentSku, platform: ws.platform, lang: "en-US", asset_slot: slot,
      extra_must: parseList(extraMust.value), extra_ban: parseList(extraBan.value),
      force,
    }, `copy-${ws.currentSku}-${ws.platform}-${slot}-${batchId}`);
    let result = res.variants;
    // 后台搜索词是机械短词，不需要文案模型；也避免模型偶发 503 卡住采纳。
    if (slot !== "copy_kw" && CORE_COPY_SLOT_DEFS.some((item) => item.key === slot)) {
      // Four low-cost text calls only after the user explicitly starts generation.
      generationProgress.value = `正在由文案模型生成${CORE_COPY_SLOT_DEFS.find((item) => item.key === slot)?.label || slot}的 3 个英文方案…`;
      result = (await m7Api.polishCopy(res.job_id)).variants;
    }
    variantsBySlot.value[slot] = result;
    if (activeSlot.value === slot) variants.value = result;
    return result;
  }

  async function generateVariants() {
    busy.value = true; errorMsg.value = "";
    const slot = activeSlot.value;
    generationProgress.value = `正在生成${CORE_COPY_SLOT_DEFS.find((s) => s.key === slot)?.label || slot}英文方案…`;
    try {
      await createSlotVariants(slot, `${Date.now()}`, true);
      useM7WorkspaceStore().showToast(`已生成 ${slot} 的 3 个英文方案`);
    } catch (error) { errorMsg.value = (error as Error).message; }
    finally { busy.value = false; generationProgress.value = ""; }
  }

  async function generateCompliantKeywords() {
    const ws = useM7WorkspaceStore();
    busy.value = true;
    errorMsg.value = "";
    generationProgress.value = "正在重新生成合规搜索词（全小写、空格分隔、<250 字节）…";
    try {
      const variants = await createSlotVariants("copy_kw", `${Date.now()}`, true);
      activateSlot("copy_kw");
      const passed = variants.find((variant) => variant.scan_result_json?.passed);
      if (passed) {
        await selectVariant(passed);
        ws.showToast("已生成并采纳一条合规的英文搜索词");
      } else {
        errorMsg.value = "重新生成的搜索词仍未通过长度校验，请改用「局部修改」手填短词";
      }
    } catch (error) {
      errorMsg.value = (error as Error).message;
    } finally {
      busy.value = false;
      generationProgress.value = "";
    }
  }

  async function generateAllCoreVariants() {
    busy.value = true; errorMsg.value = "";
    const failures: string[] = [];
    const batchId = `${Date.now()}`;
    try {
      for (const [index, slot] of CORE_COPY_SLOT_DEFS.entries()) {
        generationProgress.value = `正在生成 ${index + 1}/4：${slot.label}（英文 3 方案）`;
        try { await createSlotVariants(slot.key, batchId); }
        catch (error) { failures.push(`${slot.label}：${(error as Error).message}`); }
      }
      if (failures.length) errorMsg.value = failures.join("；");
      else useM7WorkspaceStore().showToast("四个板块各 3 个英文方案已生成，请逐项审核采纳");
    } finally { busy.value = false; generationProgress.value = ""; }
  }

  async function autoAdopt4CoreSlots() {
    const ws = useM7WorkspaceStore();
    busy.value = true;
    errorMsg.value = "";
    try {
      for (const s of CORE_COPY_SLOT_DEFS) {
        const res = await m7Api.generateCopy(
          {
            sku: ws.currentSku,
            platform: ws.platform,
            lang: lang.value,
            asset_slot: s.key,
            extra_must: parseList(extraMust.value),
            extra_ban: parseList(extraBan.value),
          },
          `auto4-${ws.currentSku}-${ws.platform}-${s.key}-${Date.now()}`
        );
        const compliant =
          res.variants.find((v) => v.scan_result_json?.passed) || res.variants[0];
        if (compliant) {
          await m7Api.selectCopyAsset(compliant.asset_id);
        }
      }
      await ws.hydrateSummary();
      loadSelectedFromSummary();
      ws.showToast("已完成 4 类核心文案一键生成与合规采纳（4/4）");
    } catch (e) {
      if (e instanceof M7ApiError) errorMsg.value = `${e.code}: ${e.message}`;
    } finally {
      busy.value = false;
    }
  }

  async function selectVariant(asset: CopyAssetDTO) {
    const ws = useM7WorkspaceStore();
    busy.value = true;
    errorMsg.value = "";
    try {
      const updated = await m7Api.selectCopyAsset(asset.asset_id);
      editingAssetId.value = updated.asset_id;
      editingText.value = updated.content_json?.text || "";
      origSnapshotText.value = updated.orig_content_json?.text || "";
      editingVersion.value = updated.version;
      editStatus.value = updated.edit_status;
      scanResult.value = updated.scan_result_json;
      await ws.hydrateSummary();
      ws.showToast(`已采纳 ${activeSlot.value} 写入交付清单`);
      return true;
    } catch (e) {
      if (e instanceof M7ApiError) {
        errorMsg.value = `${e.code}: ${e.message}`;
        if (e.data) scanResult.value = e.data as CopyScanResult;
      }
    } finally {
      busy.value = false;
    }
  }

  function scheduleRealtimeScan() {
    if (scanTimer) clearTimeout(scanTimer);
    scanTimer = setTimeout(() => {
      void runRealtimeScan();
    }, 300);
  }

  async function runRealtimeScan() {
    const ws = useM7WorkspaceStore();
    const prod = ws.currentProduct;
    if (!prod) return;
    try {
      scanResult.value = await m7Api.scanCopy({
        sku: ws.currentSku,
        platform: ws.platform,
        category: prod.category,
        asset_slot: activeSlot.value,
        text: editingText.value,
        extra_must: parseList(extraMust.value),
        extra_ban: parseList(extraBan.value),
      });
    } catch {
      // 实时提示静默忽略网络抖动，保存时由服务端兜底
    }
  }

  async function saveManualEdit() {
    if (!editingAssetId.value) return;
    if (!editingText.value.trim()) {
      errorMsg.value = "修改后的文案不能为空";
      return;
    }
    const ws = useM7WorkspaceStore();
    busy.value = true;
    errorMsg.value = "";
    isConflict409.value = false;
    try {
      const updated = await m7Api.editCopyAsset(editingAssetId.value, {
        text: editingText.value,
        version: editingVersion.value,
        extra_must: parseList(extraMust.value),
        extra_ban: parseList(extraBan.value),
      });
      editingVersion.value = updated.version;
      editStatus.value = updated.edit_status;
      scanResult.value = updated.scan_result_json;
      await ws.hydrateSummary();
      ws.showToast("微调已保存（AI 原稿保留且旧审批已自动失效）");
      return true;
    } catch (e) {
      if (e instanceof M7ApiError) {
        errorMsg.value = `${e.code}: ${e.message}`;
        if (e.code === "M7-4091") isConflict409.value = true;
        if (e.code === "M7-4221" && e.data) {
          scanResult.value = e.data as CopyScanResult;
        }
      }
    } finally {
      busy.value = false;
    }
  }

  async function refreshLatestFromServer() {
    const ws = useM7WorkspaceStore();
    await ws.hydrateSummary();
    loadSelectedFromSummary();
    ws.showToast("已同步服务端最新版本");
  }

  async function restoreOriginal() {
    if (!editingAssetId.value) return;
    const ws = useM7WorkspaceStore();
    busy.value = true;
    errorMsg.value = "";
    try {
      const updated = await m7Api.restoreCopyAsset(editingAssetId.value);
      editingText.value = updated.content_json?.text || "";
      editingVersion.value = updated.version;
      editStatus.value = updated.edit_status;
      scanResult.value = updated.scan_result_json;
      await ws.hydrateSummary();
      ws.showToast("已一键还原 AI 原稿");
    } catch (e) {
      if (e instanceof M7ApiError) errorMsg.value = `${e.code}: ${e.message}`;
    } finally {
      busy.value = false;
    }
  }

  async function polishWithModel() {
    const jobId = variants.value[0]?.job_id;
    if (!jobId) return;
    busy.value = true;
    errorMsg.value = "";
    try {
      const result = await m7Api.polishCopy(jobId);
      variants.value = result.variants;
      variantsBySlot.value[activeSlot.value] = result.variants;
      await useM7WorkspaceStore().hydrateSummary();
      useM7WorkspaceStore().showToast("文案模型润色完成，请复核后采纳；还原可恢复事实原稿");
    } catch (error) {
      errorMsg.value = (error as Error).message;
    } finally { busy.value = false; }
  }

  return {
    polishWithModel,
    activeSlot,
    lang,
    extraMust,
    extraBan,
    variants,
    variantsBySlot,
    variantsForSlot,
    activateSlot,
    editingAssetId,
    editingText,
    origSnapshotText,
    editingVersion,
    editStatus,
    scanResult,
    errorMsg,
    isConflict409,
    busy,
    parseList,
    appendMustChip,
    loadSelectedFromSummary,
    generateVariants,
    generateCompliantKeywords,
    generateAllCoreVariants,
    loadLatestCandidates,
    generationProgress,
    autoAdopt4CoreSlots,
    selectVariant,
    scheduleRealtimeScan,
    runRealtimeScan,
    saveManualEdit,
    refreshLatestFromServer,
    restoreOriginal,
  };
});
