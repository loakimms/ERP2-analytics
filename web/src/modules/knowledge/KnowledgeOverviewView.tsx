import React, { useMemo, useState } from 'react';
import { KmBadge, KmResource } from './KnowledgeCommon';
import { KnowledgeInboxView } from './KnowledgeInboxView';
import {
	DecisionTopic,
	KNOWLEDGE_BASE,
	KnowledgeGet,
	KnowledgeOverview,
	KnowledgePost,
	fmt,
	isReplyKnowledgeExcluded,
	useKnowledgeResource,
} from './knowledgeApi';

const OVERVIEW = `${KNOWLEDGE_BASE}/simple-review/inbox/overview`;
const ALL = '전체';

const TOPIC_STATUS: Record<DecisionTopic['status'], { tone: 'ok' | 'neutral' | 'warn'; text: string }> = {
	DECIDED: { tone: 'ok', text: '결정됨' },
	NO_DECISION_NEEDED: { tone: 'neutral', text: '결정 불필요' },
	OPEN: { tone: 'warn', text: '결정 필요' },
};

/** Owner 2026-12-10: the knowledge page leads with what the AI uses (confirmed guide facts), then the conflict topics
 * and how each was decided; the reply / Q&A lists follow as a folded reference while reply knowledge is excluded. */
export function KnowledgeOverviewView({ get, post }: { get: KnowledgeGet; post?: KnowledgePost }): JSX.Element {
	const overview = useKnowledgeResource<KnowledgeOverview>(get, OVERVIEW);
	return (
		<KmResource resource={overview}>
			{(o) => <OverviewBody o={o} get={get} post={post} />}
		</KmResource>
	);
}

function OverviewBody({ o, get, post }: { o: KnowledgeOverview; get: KnowledgeGet; post?: KnowledgePost }) {
	const excluded = isReplyKnowledgeExcluded(o.save);
	const [archiveOpen, setArchiveOpen] = useState(!excluded);
	return (
		<>
			<ConfirmedFacts o={o} />
			<DecisionTopics topics={o.topics} />
			<details
				className="km-advanced km-reply-archive"
				data-testid="km-reply-archive"
				open={archiveOpen}
				onToggle={(e) => setArchiveOpen(e.currentTarget.open)}
			>
				<summary>{excluded ? '답글·Q&A 자료 (참고용, 승인 제외)' : '지식 검토함 (답글·Q&A 자료)'}</summary>
				{archiveOpen ? <KnowledgeInboxView get={get} post={post} /> : null}
			</details>
		</>
	);
}

function ConfirmedFacts({ o }: { o: KnowledgeOverview }) {
	const products = useMemo(() => {
		const seen: string[] = [];
		o.facts.forEach((f) => f.products.forEach((p) => (seen.includes(p) ? null : seen.push(p))));
		return [ALL, ...seen];
	}, [o.facts]);
	const [product, setProduct] = useState(ALL);
	const shown = product === ALL ? o.facts : o.facts.filter((f) => f.products.includes(product));
	return (
		<section className="km-confirmed" data-testid="km-confirmed">
			<header className="km-inbox-head">
				<h3>
					확정 지식 <strong>{fmt(o.facts.length)}</strong>
				</h3>
				<p className="km-muted">
					답글 AI가 사실 근거로 쓰는 지식입니다. 공식 사용가이드와 대표 결정만 들어 있고, 결정 기록 번호를 함께 보여 줍니다.
				</p>
			</header>
			<div className="km-inbox-tabs" role="tablist" aria-label="제품">
				{products.map((p) => (
					<button
						key={p}
						type="button"
						role="tab"
						aria-selected={product === p}
						className={`km-inbox-tab${product === p ? ' is-selected' : ''}`}
						data-testid={`km-confirmed-product-${p}`}
						onClick={() => setProduct(p)}
					>
						{p}
					</button>
				))}
			</div>
			{o.groups.map((g) => {
				const items = shown.filter((f) => f.group === g.group);
				if (!items.length) return null;
				return (
					<details key={g.group} className="km-confirmed-group" data-testid={`km-confirmed-group-${g.group}`}>
						<summary>
							{g.label} <strong>{fmt(items.length)}</strong>
						</summary>
						<ul className="km-confirmed-list">
							{items.map((f) => (
								<li key={f.unit_key} data-testid={`km-confirmed-fact-${f.unit_key}`}>
									<span className="km-confirmed-text">{f.text}</span>
									<span className="km-inbox-points">
										{f.products.map((p) => (
											<KmBadge key={p}>{p}</KmBadge>
										))}
										<KmBadge tone={f.source_kind === 'OWNER_DECISION' ? 'ok' : 'neutral'}>
											{f.source_kind === 'OWNER_DECISION' ? `대표 결정${f.record ? ` ${f.record}` : ''}` : '공식 사용가이드'}
										</KmBadge>
									</span>
								</li>
							))}
						</ul>
					</details>
				);
			})}
			{o.held.length ? (
				<details className="km-confirmed-group" data-testid="km-confirmed-held">
					<summary>
						보류 중 (답글 AI가 쓰지 않음) <strong>{fmt(o.held.length)}</strong>
					</summary>
					<ul className="km-confirmed-list">
						{o.held.map((h) => (
							<li key={h.unit_key}>
								<span className="km-confirmed-text">{h.text}</span>
								{h.basis ? <span className="km-muted">{h.basis}</span> : null}
							</li>
						))}
					</ul>
				</details>
			) : null}
		</section>
	);
}

function DecisionTopics({ topics }: { topics: DecisionTopic[] }) {
	const open = topics.filter((t) => t.status === 'OPEN').length;
	return (
		<section className="km-topics" data-testid="km-topics">
			<header className="km-inbox-head">
				<h3>충돌 주제와 결정</h3>
				<p className="km-muted">
					답글·Q&amp;A·표준 사용법 앱의 내용이 서로 달랐던 문장을 주제로 묶었습니다.
					{open ? ` 결정이 필요한 주제 ${fmt(open)}개가 남아 있습니다.` : ' 모든 주제가 정리됐습니다.'}
				</p>
			</header>
			<div className="km-topic-cards">
				{topics.map((t) => {
					const st = TOPIC_STATUS[t.status];
					return (
						<article key={t.claim_type} className="km-topic-card" data-testid={`km-topic-${t.claim_type}`}>
							<header>
								<strong>{t.label}</strong> <KmBadge tone={st.tone}>{st.text}</KmBadge>
							</header>
							<p className="km-muted">
								묶음 {fmt(t.sentences)} · 근거 답글 {fmt(t.source_replies)}
								{t.question ? ` · ${t.question}` : ''}
							</p>
							{t.decision ? <p className="km-topic-decision">{t.decision}</p> : null}
							{t.record ? <p className="km-muted">기록 {t.record}</p> : null}
						</article>
					);
				})}
			</div>
		</section>
	);
}
