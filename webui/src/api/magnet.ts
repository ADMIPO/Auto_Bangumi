import type { MagnetAction, MagnetConflict, MagnetJob } from '#/magnet';
import type { BangumiAPI, BangumiRule } from '#/bangumi';
import type { ApiSuccess } from '#/api';

function toApiRule(rule: BangumiRule): BangumiAPI {
  return {
    ...rule,
    filter: rule.filter.join(','),
    rss_link: rule.rss_link.join(','),
  };
}

export const apiMagnet = {
  /** 提交磁链，返回任务 id */
  async submit(magnet: string) {
    const { data } = await axios.post<{ job_id: string; status: string }>(
      'api/v1/magnet/analysis',
      { magnet }
    );
    return data!;
  },

  /** 列出所有解析任务 */
  async jobs() {
    const { data } = await axios.get<MagnetJob[]>('api/v1/magnet/jobs');
    return data!;
  },

  /** 对就绪任务执行动作 */
  async confirm(job_id: string, action: MagnetAction) {
    const { data } = await axios.post<ApiSuccess>('api/v1/magnet/confirm', {
      job_id,
      action,
    });
    return data!;
  },

  /** 移除任务（解析中/就绪的同时清理 qB 种子） */
  async dismiss(job_id: string) {
    const { data } = await axios.delete<ApiSuccess>(
      `api/v1/magnet/job/${job_id}`
    );
    return data!;
  },

  /** 整季 RSS 收集前的冲突预检 */
  async rssConflict(rule: BangumiRule) {
    const { data } = await axios.post<{ conflict: MagnetConflict | null }>(
      'api/v1/magnet/rss-conflict',
      toApiRule(rule)
    );
    return data!;
  },

  /** 带替换/补全语义的整季 RSS 收集 */
  async rssCollect(rule: BangumiRule, action: MagnetAction) {
    const { data } = await axios.post<ApiSuccess>('api/v1/magnet/rss-collect', {
      data: toApiRule(rule),
      action,
    });
    return data!;
  },
};
