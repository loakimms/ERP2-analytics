import React from 'react';
import { ERROR_MESSAGES, KnowledgeError, Resource, formatKst } from './knowledgeApi';

export function KmSection({ title, description, children, actions }: { title: string; description?: React.ReactNode; children: React.ReactNode; actions?: React.ReactNode }) {
	return (
		<section className="km-section" aria-label={title}>
			<header className="km-section-head">
				<div>
					<h3 className="km-section-title">{title}</h3>
					{description ? <p className="km-section-desc">{description}</p> : null}
				</div>
				{actions ? <div className="km-section-actions">{actions}</div> : null}
			</header>
			{children}
		</section>
	);
}

export type MetricBasis = { source: string; observedAt: string; unit: string; condition: string };

export function KmBasis({ basis }: { basis: MetricBasis }) {
	return (
		<dl className="km-basis">
			<div>
				<dt>출처</dt>
				<dd>{basis.source}</dd>
			</div>
			<div>
				<dt>기준 시각</dt>
				<dd>{basis.observedAt}</dd>
			</div>
			<div>
				<dt>집계 단위</dt>
				<dd>{basis.unit}</dd>
			</div>
			<div>
				<dt>계산 조건</dt>
				<dd>{basis.condition}</dd>
			</div>
		</dl>
	);
}

export type NoticeTone = 'info' | 'warn' | 'error' | 'muted';

export function KmNotice({ tone = 'info', title, children, testId }: { tone?: NoticeTone; title: string; children?: React.ReactNode; testId?: string }) {
	return (
		<div className={`km-notice km-notice-${tone}`} role={tone === 'error' ? 'alert' : 'status'} data-testid={testId}>
			<strong className="km-notice-title">{title}</strong>
			{children ? <div className="km-notice-body">{children}</div> : null}
		</div>
	);
}

export function KmErrorNotice({ error, onRetry }: { error: KnowledgeError; onRetry?: () => void }) {
	const msg = ERROR_MESSAGES[error.kind];
	const tone: NoticeTone = error.kind === 'NOT_CONFIGURED' || error.kind === 'NOT_FOUND' ? 'warn' : 'error';
	return (
		<KmNotice tone={tone} title={msg.title} testId={`km-error-${error.kind}`}>
			<p>{msg.guide}</p>
			<p className="km-muted">
				{error.status ? `응답 상태 ${error.status}` : '응답 없음'}
				{error.code && error.kind !== 'SERVER' ? ` · 코드 ${error.code}` : ''}
			</p>
			{onRetry ? (
				<button type="button" className="km-btn" onClick={onRetry}>
					다시 불러오기
				</button>
			) : null}
		</KmNotice>
	);
}

export function KmResource<T>({ resource, children, loadingText = '불러오는 중…' }: { resource: Resource<T>; children: (data: T) => React.ReactNode; loadingText?: string }) {
	if (resource.status === 'error' && resource.error) return <KmErrorNotice error={resource.error} onRetry={resource.reload} />;
	if (resource.status === 'loading' || resource.data === null) return <p className="km-muted">{loadingText}</p>;
	return <>{children(resource.data)}</>;
}

export function KmDetails({ summary = '상세 식별 정보 (내부 ID·버전)', children }: { summary?: string; children: React.ReactNode }) {
	return (
		<details className="km-details">
			<summary>{summary}</summary>
			<div className="km-details-body">{children}</div>
		</details>
	);
}

export function KmSelectButton({ selected, onClick, children, ariaLabel }: { selected: boolean; onClick: () => void; children: React.ReactNode; ariaLabel?: string }) {
	return (
		<button type="button" className={`km-select${selected ? ' is-selected' : ''}`} aria-pressed={selected} aria-label={ariaLabel} onClick={onClick}>
			<span className="km-select-mark" aria-hidden="true">
				{selected ? '✓' : ''}
			</span>
			<span>{children}</span>
			{selected ? <span className="km-select-text">선택됨</span> : null}
		</button>
	);
}

export function KmBadge({ tone = 'neutral', children }: { tone?: 'neutral' | 'ok' | 'warn' | 'error' | 'off'; children: React.ReactNode }) {
	return <span className={`km-badge km-badge-${tone}`}>{children}</span>;
}

export const fetchedAtText = (r: Resource<unknown>) => (r.fetchedAt ? `${formatKst(r.fetchedAt)} 조회` : '조회 전');

export function KmDisabledAction({ label, reason }: { label: string; reason: string }) {
	return (
		<div className="km-disabled-action">
			<button type="button" className="km-btn" disabled aria-disabled="true" title={reason}>
				{label}
			</button>
			<span className="km-muted">{reason}</span>
		</div>
	);
}
