import { BUILT_IN_EXCLUDED_APPS, SENSITIVE_WINDOW_MARKERS } from '../../../shared/rewindExclusions'
import { getInsightDenylist } from '../../insight/state'
import { rewindQueryExclusions } from '../../rewind/rewindSettings'

/** Re-read the current selection for each query, including during a long turn. */
export function queryExclusions(): string[] {
  return [
    ...BUILT_IN_EXCLUDED_APPS,
    ...SENSITIVE_WINDOW_MARKERS,
    ...rewindQueryExclusions(),
    ...getInsightDenylist()
  ]
}
