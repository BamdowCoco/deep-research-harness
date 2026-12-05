/** 耗时格式化：短于 1 秒用毫秒，其余一律用秒/分。
 *
 * 为什么不在模板里直接拼 `ms`：节点耗时动辄 20–40 秒，`38480ms` 需要心算；
 * 界面上应以人能直接读的单位呈现，单位随量级切换。
 *
 * @param ms 毫秒数，允许 null/0（表示尚未产生耗时）
 * @returns 形如 `640ms` / `21s` / `1m05s`；无效值返回破折号
 */
export function formatDuration(ms: number | null | undefined): string {
  if (!ms || ms <= 0) return "—";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 60_000) {
    const seconds = ms / 1000;
    return `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)}s`;
  }
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  return `${minutes}m${String(seconds).padStart(2, "0")}s`;
}