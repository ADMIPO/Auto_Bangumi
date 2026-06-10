<script lang="ts" setup>
import { CheckOne, CloseOne, Magnet } from '@icon-park/vue-next';
import { NSpin } from 'naive-ui';
import type { MagnetAction, MagnetJob } from '#/magnet';

const store = useMagnetStore();
const { jobs } = storeToRefs(store);
const { getAll } = useBangumiStore();
const message = useMessage();
const { t } = useI18n();

const selected = ref<MagnetJob | null>(null);
const showDialog = ref(false);
const acting = ref(false);

onMounted(async () => {
  await store.refresh();
  if (jobs.value.length > 0) {
    store.startPolling();
  }
});

onBeforeUnmount(() => {
  store.stopPolling();
});

const posterSrc = computed(() =>
  selected.value?.bangumi?.poster_link
    ? resolvePosterUrl(selected.value.bangumi.poster_link)
    : ''
);

// 选中的任务在轮询中保持最新
watch(jobs, (list: MagnetJob[]) => {
  if (selected.value) {
    const updated = list.find((j: MagnetJob) => j.id === selected.value!.id);
    if (updated) {
      selected.value = updated;
    } else {
      showDialog.value = false;
      selected.value = null;
    }
  }
});

function onPillClick(job: MagnetJob) {
  if (job.status === 'failed') {
    // 失败条目：点击消失（后端已清理 qB 种子）
    store.dismiss(job.id);
  } else if (job.status === 'ready') {
    selected.value = job;
    showDialog.value = true;
  }
}

/** 把集数列表压缩成 "1-13, 15" 的形式 */
function fmtEpisodes(eps: number[]): string {
  if (!eps || eps.length === 0) return '-';
  const sorted = [...eps].sort((a, b) => a - b);
  const parts: string[] = [];
  let start = sorted[0];
  let prev = sorted[0];
  for (let i = 1; i <= sorted.length; i++) {
    const cur = sorted[i];
    if (cur !== prev + 1) {
      parts.push(start === prev ? `${start}` : `${start}-${prev}`);
      start = cur;
    }
    prev = cur;
  }
  return parts.join(', ');
}

async function act(action: MagnetAction) {
  if (!selected.value || acting.value) return;
  acting.value = true;
  try {
    await store.confirm(selected.value.id, action);
    message.success(t('magnet.started'));
    showDialog.value = false;
    selected.value = null;
    getAll();
  } catch (e: unknown) {
    const err = e as { response?: { data?: { msg_zh?: string } } };
    message.error(err?.response?.data?.msg_zh ?? 'Action failed');
  } finally {
    acting.value = false;
  }
}

async function cancelJob() {
  if (!selected.value) return;
  await store.dismiss(selected.value.id);
  showDialog.value = false;
  selected.value = null;
}
</script>

<template>
  <!-- 右下角任务状态条 -->
  <Teleport to="body">
    <div v-if="jobs.length > 0" class="magnet-pills">
      <TransitionGroup name="pill">
        <button
          v-for="job in jobs"
          :key="job.id"
          class="magnet-pill"
          :class="`magnet-pill--${job.status}`"
          @click="onPillClick(job)"
        >
          <NSpin v-if="job.status === 'parsing'" :size="14" />
          <CheckOne v-else-if="job.status === 'ready'" theme="outline" size="16" />
          <CloseOne v-else theme="outline" size="16" />
          <span class="pill-text">
            <template v-if="job.status === 'parsing'">
              {{ $t('magnet.parsing') }}
            </template>
            <template v-else-if="job.status === 'ready'">
              {{ job.bangumi?.official_title }} S{{ job.bangumi?.season }}
            </template>
            <template v-else>{{ $t('magnet.parse_failed') }}</template>
          </span>
        </button>
      </TransitionGroup>
    </div>
  </Teleport>

  <!-- 设置对话框 -->
  <Teleport to="body">
    <Transition name="modal">
      <div
        v-if="showDialog && selected"
        class="magnet-backdrop"
        @click.self="showDialog = false"
      >
        <div class="magnet-modal" role="dialog" aria-modal="true">
          <header class="magnet-header">
            <Magnet theme="outline" size="18" />
            <h2 class="magnet-title">{{ $t('magnet.dialog_title') }}</h2>
          </header>

          <div class="magnet-content">
            <!-- 番剧信息 -->
            <div class="magnet-bangumi">
              <div v-if="selected.bangumi?.poster_link" class="magnet-poster">
                <img :src="posterSrc" :alt="selected.bangumi.official_title" />
              </div>
              <div class="magnet-meta">
                <p class="magnet-name">
                  {{ selected.bangumi?.official_title }}
                  <span class="magnet-season">S{{ selected.bangumi?.season }}</span>
                </p>
                <p v-if="selected.bangumi?.group_name" class="magnet-sub">
                  {{ selected.bangumi.group_name }}
                  <template v-if="selected.bangumi.dpi"> · {{ selected.bangumi.dpi }}</template>
                </p>
                <p class="magnet-sub magnet-sub--dim">{{ selected.torrent_name }}</p>
              </div>
            </div>

            <!-- 集数信息 -->
            <div class="magnet-rows">
              <div class="magnet-row">
                <span class="row-label">{{ $t('magnet.episodes') }}</span>
                <span class="row-value">{{ fmtEpisodes(selected.episodes) }}</span>
              </div>
              <div v-if="selected.spans_seasons" class="magnet-warn">
                {{ $t('magnet.spans_seasons_hint') }}
              </div>

              <!-- 冲突信息 -->
              <template v-if="selected.conflict">
                <div class="magnet-row">
                  <span class="row-label">{{ $t('magnet.conflict_existing') }}</span>
                  <span class="row-value">
                    {{ selected.conflict.official_title }}
                    S{{ selected.conflict.season }}
                    <template v-if="selected.conflict.group_name">
                      ({{ selected.conflict.group_name }})
                    </template>
                  </span>
                </div>
                <div class="magnet-row">
                  <span class="row-label">{{ $t('magnet.conflict_existing_eps') }}</span>
                  <span class="row-value">
                    {{ fmtEpisodes(selected.conflict.existing_episodes) }}
                  </span>
                </div>
                <div class="magnet-row">
                  <span class="row-label">{{ $t('magnet.conflict_missing_eps') }}</span>
                  <span class="row-value">
                    {{ fmtEpisodes(selected.conflict.missing_episodes) }}
                  </span>
                </div>
                <div class="magnet-warn">{{ $t('magnet.replace_hint') }}</div>
              </template>
              <div v-else class="magnet-hint">{{ $t('magnet.no_conflict_hint') }}</div>
            </div>
          </div>

          <footer class="magnet-footer">
            <ab-button size="small" type="secondary" @click="cancelJob">
              {{ $t('magnet.cancel_job') }}
            </ab-button>
            <div class="footer-actions">
              <template v-if="selected.conflict">
                <ab-button size="small" :loading="acting" @click="act('complete')">
                  {{ $t('magnet.action_complete') }}
                </ab-button>
                <ab-button size="small" :loading="acting" @click="act('replace')">
                  {{ $t('magnet.action_replace') }}
                </ab-button>
              </template>
              <template v-else>
                <ab-button size="small" :loading="acting" @click="act('new')">
                  {{ $t('magnet.action_new') }}
                </ab-button>
              </template>
            </div>
          </footer>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style lang="scss" scoped>
.magnet-pills {
  position: fixed;
  right: 24px;
  bottom: 24px;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 8px;
  z-index: var(--z-modal, 1000);
}

.magnet-pill {
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: 280px;
  padding: 10px 16px;
  font-size: 13px;
  font-family: inherit;
  font-weight: 500;
  color: var(--color-text);
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-full, 9999px);
  box-shadow: var(--shadow-lg);
  cursor: pointer;
  transition: all var(--transition-fast);

  &:hover {
    transform: translateY(-1px);
  }

  &--ready {
    color: var(--color-success);
    border-color: color-mix(in srgb, var(--color-success) 40%, transparent);
  }

  &--failed {
    color: var(--color-danger, #e54d2e);
    border-color: color-mix(in srgb, var(--color-danger, #e54d2e) 40%, transparent);
  }
}

.pill-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pill-enter-active,
.pill-leave-active {
  transition: all 200ms ease;
}

.pill-enter-from,
.pill-leave-to {
  opacity: 0;
  transform: translateY(8px);
}

.magnet-backdrop {
  position: fixed;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--color-overlay);
  z-index: var(--z-modal);
  padding: 16px;
}

.magnet-modal {
  width: 100%;
  max-width: 440px;
  display: flex;
  flex-direction: column;
  background: var(--color-surface);
  border-radius: var(--radius-xl);
  box-shadow: var(--shadow-lg);
  overflow: hidden;
}

.magnet-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 16px 20px;
  border-bottom: 1px solid var(--color-border);
}

.magnet-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--color-text);
  margin: 0;
}

.magnet-content {
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.magnet-bangumi {
  display: flex;
  gap: 12px;
}

.magnet-poster {
  width: 60px;
  height: 84px;
  flex-shrink: 0;
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--color-surface-hover);

  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
}

.magnet-meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.magnet-name {
  font-size: 15px;
  font-weight: 600;
  color: var(--color-text);
  margin: 0;
}

.magnet-season {
  color: var(--color-primary);
  margin-left: 4px;
}

.magnet-sub {
  font-size: 12px;
  color: var(--color-text-secondary);
  margin: 0;

  &--dim {
    color: var(--color-text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.magnet-rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 14px;
  background: var(--color-surface-hover);
  border-radius: var(--radius-md);
}

.magnet-row {
  display: flex;
  gap: 12px;
  font-size: 13px;
}

.row-label {
  flex-shrink: 0;
  width: 76px;
  font-weight: 500;
  color: var(--color-text-secondary);
}

.row-value {
  flex: 1;
  min-width: 0;
  color: var(--color-text);
  word-break: break-all;
}

.magnet-warn {
  font-size: 12px;
  color: var(--color-warning);
}

.magnet-hint {
  font-size: 12px;
  color: var(--color-text-muted);
}

.magnet-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 20px;
  border-top: 1px solid var(--color-border);
}

.footer-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.modal-enter-active,
.modal-leave-active {
  transition: opacity 200ms ease;

  .magnet-modal {
    transition: transform 200ms ease, opacity 200ms ease;
  }
}

.modal-enter-from,
.modal-leave-to {
  opacity: 0;

  .magnet-modal {
    transform: scale(0.95) translateY(10px);
    opacity: 0;
  }
}
</style>
