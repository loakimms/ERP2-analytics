import { describe, expect, it } from 'vitest';
import { batchSkippedBeforeRun } from './ReviewAnalysisView';

describe('batchSkippedBeforeRun', () => {
	it('does not count drafts made earlier in the same run as skipped', () => {
		// Second request: 300 pre-existing drafts + the 30 made by the first request are skipped as existing.
		expect(batchSkippedBeforeRun({ skipped_existing: 330, skipped_replied: 2 }, 30)).toBe(302);
	});
	it('never goes below the replied count', () => {
		expect(batchSkippedBeforeRun({ skipped_existing: 5, skipped_replied: 1 }, 30)).toBe(1);
	});
});
