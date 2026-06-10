export interface MagnetJobBangumi {
  official_title: string;
  title_raw: string;
  season: number;
  group_name: string | null;
  dpi: string | null;
  poster_link: string | null;
}

export interface MagnetConflict {
  bangumi_id: number;
  official_title: string;
  season: number;
  group_name: string | null;
  existing_episodes: number[];
  missing_episodes: number[];
  overlap_episodes: number[];
}

export type MagnetJobStatus = 'parsing' | 'ready' | 'failed';

export interface MagnetJob {
  id: string;
  status: MagnetJobStatus;
  error: string | null;
  torrent_name: string | null;
  episodes: number[];
  spans_seasons: boolean;
  conflict: MagnetConflict | null;
  bangumi: MagnetJobBangumi | null;
}

export type MagnetAction = 'new' | 'complete' | 'replace';
