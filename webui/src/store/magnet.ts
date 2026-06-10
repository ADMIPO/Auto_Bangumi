import type { MagnetAction, MagnetJob } from '#/magnet';

/** 磁链解析任务：提交、轮询、确认动作（右下角状态条数据源） */
export const useMagnetStore = defineStore('magnet', () => {
  const jobs = ref<MagnetJob[]>([]);
  let timer: ReturnType<typeof setInterval> | null = null;

  async function refresh() {
    try {
      jobs.value = await apiMagnet.jobs();
    } catch {
      // 未登录或后端不可用时静默
    }
    // 没有任务时停止轮询
    if (jobs.value.length === 0) {
      stopPolling();
    }
  }

  function startPolling() {
    if (timer) return;
    timer = setInterval(refresh, 3000);
  }

  function stopPolling() {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
  }

  async function submit(magnet: string) {
    const res = await apiMagnet.submit(magnet);
    await refresh();
    startPolling();
    return res;
  }

  async function confirm(jobId: string, action: MagnetAction) {
    const res = await apiMagnet.confirm(jobId, action);
    await refresh();
    return res;
  }

  async function dismiss(jobId: string) {
    await apiMagnet.dismiss(jobId);
    await refresh();
  }

  return {
    jobs,
    refresh,
    startPolling,
    stopPolling,
    submit,
    confirm,
    dismiss,
  };
});
